#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

#[cfg(not(windows))]
fn main() { eprintln!("osu! Focus v2 requires Windows."); }

#[cfg(windows)]
mod win {
    use std::{fs, os::windows::ffi::OsStrExt, path::PathBuf, sync::{Arc, Mutex, atomic::{AtomicBool, Ordering}}, thread, time::{Duration, Instant}};
    use serde::{Deserialize, Serialize};
    use slint::{ComponentHandle, SharedString};
    use sysinfo::{Pid, ProcessRefreshKind, ProcessesToUpdate, System};
    use windows::{core::{Interface, PCWSTR}, Win32::{Media::Audio::{PlaySoundW, SND_ASYNC, SND_FILENAME, SND_NODEFAULT, eMultimedia, eRender, IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator, ISimpleAudioVolume, MMDeviceEnumerator}, System::Com::{CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_ALL, COINIT_MULTITHREADED}}};

    slint::include_modules!();

    #[derive(Clone, Serialize, Deserialize)]
    #[serde(default)]
    struct Theme { accent: String, background: String, panel: String }
    impl Default for Theme {
        fn default() -> Self { Self { accent:"#f48fbd".into(), background:"#141318".into(), panel:"#211e27".into() } }
    }
    #[derive(Clone, Serialize, Deserialize)]
    #[serde(default)]
    struct Config {
        target_volume: i32, restore_delay: i32, enabled: bool, minimize_to_tray: bool,
        fade_down: i32, fade_up: i32, sound_enabled: bool, sound_volume: i32, theme: Theme,
    }
    impl Default for Config {
        fn default() -> Self { Self { target_volume:10, restore_delay:3, enabled:false, minimize_to_tray:true, fade_down:400, fade_up:600, sound_enabled:true, sound_volume:8, theme:Theme::default() } }
    }
    #[derive(Clone)]
    struct View { title: String, detail: String, volume: String }
    impl Default for View { fn default() -> Self { Self { title:"Monitoring".into(), detail:"Waiting for tosu...".into(), volume:"—".into() } } }
    struct Shared {
        settings: Mutex<Config>, status: Mutex<View>,
        playing: AtomicBool, reachable: AtomicBool, manual_duck: AtomicBool, manual_restore: AtomicBool,
        stop: AtomicBool,
    }
    impl Shared {
        fn new(config: Config) -> Self { Self { settings:Mutex::new(config), status:Mutex::new(View::default()), playing:AtomicBool::new(false), reachable:AtomicBool::new(false), manual_duck:AtomicBool::new(false), manual_restore:AtomicBool::new(false), stop:AtomicBool::new(false) } }
        fn set_status(&self, title:&str, detail:&str, volume:Option<f32>) {
            let mut s=self.status.lock().unwrap();
            s.title=title.into(); s.detail=detail.into();
            s.volume=volume.map(|x|format!("{}%",(x.clamp(0.0,1.0)*100.0).round() as i32)).unwrap_or_else(||"—".into());
        }
    }
    fn settings_path()->PathBuf { std::env::current_exe().unwrap_or_else(|_|PathBuf::from(".")).with_file_name("settings.json") }
    fn read_settings()->Config { fs::read_to_string(settings_path()).ok().and_then(|s|serde_json::from_str(&s).ok()).unwrap_or_default() }
    fn save_settings(config:&Config) { if let Ok(s)=serde_json::to_string_pretty(config) { let _=fs::write(settings_path(),s); } }
    fn valid_hex(s:&str)->bool { s.len()==7 && s.starts_with('#') && s[1..].bytes().all(|b|b.is_ascii_hexdigit()) }
    fn parse_color(s:&str)->slint::Color {
        let s=if valid_hex(s) { s } else { "#f48fbd" };
        slint::Color::from_rgb_u8(u8::from_str_radix(&s[1..3],16).unwrap_or(244),u8::from_str_radix(&s[3..5],16).unwrap_or(143),u8::from_str_radix(&s[5..7],16).unwrap_or(189))
    }

    fn mix_channel(a:u8,b:u8,t:f32)->u8 { ((a as f32)+((b as f32)-(a as f32))*t).round().clamp(0.0,255.0) as u8 }
    fn contrast_ink(s:&str)->slint::Color {
        let s=if valid_hex(s) { s } else { "#f48fbd" };
        let r=u8::from_str_radix(&s[1..3],16).unwrap_or(244) as f32/255.0;
        let g=u8::from_str_radix(&s[3..5],16).unwrap_or(143) as f32/255.0;
        let b=u8::from_str_radix(&s[5..7],16).unwrap_or(189) as f32/255.0;
        let lin=|v:f32| if v<=0.04045 { v/12.92 } else { ((v+0.055)/1.055).powf(2.4) };
        let lum=0.2126*lin(r)+0.7152*lin(g)+0.0722*lin(b);
        if lum > 0.34 { slint::Color::from_rgb_u8(0x14,0x13,0x18) } else { slint::Color::from_rgb_u8(0xF3,0xED,0xF5) }
    }
    fn display_accent(s:&str)->slint::Color {
        let s=if valid_hex(s) { s } else { "#f48fbd" };
        let r=u8::from_str_radix(&s[1..3],16).unwrap_or(244);
        let g=u8::from_str_radix(&s[3..5],16).unwrap_or(143);
        let b=u8::from_str_radix(&s[5..7],16).unwrap_or(189);
        let lin=|v:f32| if v<=0.04045 { v/12.92 } else { ((v+0.055)/1.055).powf(2.4) };
        let lum=0.2126*lin(r as f32/255.0)+0.7152*lin(g as f32/255.0)+0.0722*lin(b as f32/255.0);
        if lum < 0.20 {
            slint::Color::from_rgb_u8(mix_channel(r,255,0.55), mix_channel(g,255,0.55), mix_channel(b,255,0.55))
        } else { slint::Color::from_rgb_u8(r,g,b) }
    }
    // Native Windows Choose Color dialog. COLORREF packs bytes in BGR order.
    #[repr(C)]
    struct ChooseColorOptions {
        size: u32,
        owner: isize,
        instance: isize,
        rgb_result: u32,
        custom_colors: *mut u32,
        flags: u32,
        user_data: isize,
        hook: usize,
        template_name: *const u16,
    }
    #[link(name = "comdlg32")]
    extern "system" { fn ChooseColorW(options: *mut ChooseColorOptions) -> i32; }
    fn pick_windows_color(initial: &str) -> Option<String> {
        let hex = if valid_hex(initial) { initial } else { "#f48fbd" };
        let red = u32::from_str_radix(&hex[1..3], 16).ok()?;
        let green = u32::from_str_radix(&hex[3..5], 16).ok()?;
        let blue = u32::from_str_radix(&hex[5..7], 16).ok()?;
        let mut custom_colors = [0x00ffffffu32; 16];
        let mut dialog = ChooseColorOptions {
            size: std::mem::size_of::<ChooseColorOptions>() as u32,
            owner: 0,
            instance: 0,
            rgb_result: red | green << 8 | blue << 16,
            custom_colors: custom_colors.as_mut_ptr(),
            flags: 0x00000001 | 0x00000002, // CC_RGBINIT | CC_FULLOPEN
            user_data: 0,
            hook: 0,
            template_name: std::ptr::null(),
        };
        if unsafe { ChooseColorW(&mut dialog) } == 0 { return None; }
        let value = dialog.rgb_result;
        Some(format!("#{:02x}{:02x}{:02x}", value & 0xff, (value >> 8) & 0xff, (value >> 16) & 0xff))
    }

    fn secondary_button_color(s:&str)->slint::Color {
        let c = parse_color(s);
        let (r,g,b) = (c.red(), c.green(), c.blue());
        slint::Color::from_rgb_u8(
            mix_channel(0x30, r, 0.42),
            mix_channel(0x2b, g, 0.42),
            mix_channel(0x37, b, 0.42),
        )
    }

    fn push_colors(ui:&App,c:&Theme) {
        ui.set_accent_color(parse_color(&c.accent));
        ui.set_background_color(parse_color(&c.background));
        ui.set_panel_color(parse_color(&c.panel));
        ui.set_accent_ink_color(contrast_ink(&c.accent));
        ui.set_accent_display_color(display_accent(&c.accent));
        ui.set_secondary_button_color(secondary_button_color(&c.accent));
    }

    fn pull_ui(ui:&App, shared:&Shared) {
        let mut cfg=shared.settings.lock().unwrap();
        cfg.enabled=ui.get_enabled(); cfg.sound_enabled=ui.get_sounds(); cfg.minimize_to_tray=ui.get_tray_on_close();
        cfg.target_volume=ui.get_target_volume().clamp(0,100); cfg.sound_volume=ui.get_ping_volume().clamp(0,100);
        cfg.fade_down=ui.get_fade_down().clamp(0,5000); cfg.fade_up=ui.get_fade_up().clamp(0,5000);
        cfg.restore_delay=ui.get_restore_delay().clamp(0,30);
        let a=ui.get_accent_hex().to_string(); let b=ui.get_background_hex().to_string(); let p=ui.get_panel_hex().to_string();
        if valid_hex(&a) { cfg.theme.accent=a; } if valid_hex(&b) { cfg.theme.background=b; } if valid_hex(&p) { cfg.theme.panel=p; }
        save_settings(&cfg);
        push_colors(ui,&cfg.theme);
    }
    fn push_ui(ui:&App,c:&Config) {
        ui.set_enabled(c.enabled); ui.set_sounds(c.sound_enabled); ui.set_tray_on_close(c.minimize_to_tray);
        ui.set_target_volume(c.target_volume); ui.set_ping_volume(c.sound_volume);
        ui.set_fade_down(c.fade_down); ui.set_fade_up(c.fade_up); ui.set_restore_delay(c.restore_delay);
        ui.set_accent_hex(c.theme.accent.clone().into()); ui.set_background_hex(c.theme.background.clone().into()); ui.set_panel_hex(c.theme.panel.clone().into());
        push_colors(ui,&c.theme);
    }

    // tosu I/O happens on a separate thread. A 150ms timeout will never block UI input.
    fn detector(shared:Arc<Shared>) {
        let agent=ureq::AgentBuilder::new().timeout(Duration::from_millis(150)).build();
        while !shared.stop.load(Ordering::Relaxed) {
            let state=agent.get("http://127.0.0.1:24050/json").call().ok()
                .and_then(|response|response.into_json::<serde_json::Value>().ok())
                .and_then(|json|json.get("menu")?.get("state")?.as_i64());
            shared.reachable.store(state.is_some(),Ordering::Relaxed);
            shared.playing.store(state==Some(2),Ordering::Relaxed);
            thread::sleep(Duration::from_millis(250));
        }
    }

    // COM pointers are created and used only on this audio thread (never sent across threads).
    fn find_discord(system:&mut System)->Option<ISimpleAudioVolume> {
        system.refresh_processes_specifics(ProcessesToUpdate::All,true,ProcessRefreshKind::nothing());
        unsafe {
            let en:IMMDeviceEnumerator=CoCreateInstance(&MMDeviceEnumerator,None,CLSCTX_ALL).ok()?;
            let device=en.GetDefaultAudioEndpoint(eRender,eMultimedia).ok()?;
            let manager:IAudioSessionManager2=device.Activate(CLSCTX_ALL,None).ok()?;
            let sessions=manager.GetSessionEnumerator().ok()?;
            for i in 0..sessions.GetCount().ok()? {
                let session=sessions.GetSession(i).ok()?;
                let control:IAudioSessionControl2=match session.cast() { Ok(c)=>c,Err(_)=>continue };
                let pid=match control.GetProcessId() { Ok(pid)=>pid,Err(_)=>continue };
                if let Some(process)=system.process(Pid::from_u32(pid)) {
                    let name=process.name().to_string_lossy().to_lowercase();
                    if matches!(name.as_str(),"discord.exe"|"discordcanary.exe"|"discordptb.exe") {
                        if let Ok(volume)=session.cast::<ISimpleAudioVolume>() { return Some(volume); }
                    }
                }
            }
        }
        None
    }
    // Generate 120ms sine-wave WAV at the requested volume, played asynchronously.
    // WAV files are small, and only generated when a fade begins.
    fn play_ping(up:bool, volume:i32) {
        if volume<=0 { return; }
        let hz=if up { 880.0 } else { 440.0 };
        let rate=22050u32;
        let count=(rate as f32 * 0.12) as u32;
        let mut wav=Vec::with_capacity((44+count*2) as usize);
        let pcm_len=count*2;
        wav.extend_from_slice(b"RIFF");wav.extend_from_slice(&(36+pcm_len).to_le_bytes());
        wav.extend_from_slice(b"WAVEfmt "); wav.extend_from_slice(&16u32.to_le_bytes());
        wav.extend_from_slice(&1u16.to_le_bytes());wav.extend_from_slice(&1u16.to_le_bytes());
        wav.extend_from_slice(&rate.to_le_bytes());wav.extend_from_slice(&(rate*2).to_le_bytes());
        wav.extend_from_slice(&2u16.to_le_bytes());wav.extend_from_slice(&16u16.to_le_bytes());
        wav.extend_from_slice(b"data");wav.extend_from_slice(&pcm_len.to_le_bytes());
        for i in 0..count {
            let t=i as f32 / rate as f32;
            let fade=(1.0-(i as f32/count as f32)).powi(3);
            let sample=((std::f32::consts::TAU*hz*t).sin()*fade*volume.clamp(0,100) as f32/100.0*32767.0) as i16;
            wav.extend_from_slice(&sample.to_le_bytes());
        }
        let path=std::env::temp_dir().join(format!("osu-focus-ping-{}-{}.wav",if up {"up"}else{"down"},volume));
        if fs::write(&path,wav).is_ok() {
            let wide:Vec<u16>=path.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
            unsafe {let _=PlaySoundW(PCWSTR(wide.as_ptr()),None,SND_ASYNC|SND_FILENAME|SND_NODEFAULT);}
        }
    }
    struct Fade { from:f32, to:f32, started:Instant, millis:u64 }
    impl Fade {
        fn sample(&self)->(f32,bool) {
            let p=(self.started.elapsed().as_secs_f32()*1000.0/self.millis.max(1) as f32).min(1.0);
            let t=p*p*(3.0-2.0*p);
            (self.from+(self.to-self.from)*t,p>=1.0)
        }
    }
    fn audio_worker(shared:Arc<Shared>) {
        unsafe { let _=CoInitializeEx(None,COINIT_MULTITHREADED); }
        let mut sys=System::new();
        let mut session:Option<ISimpleAudioVolume>=None;
        let mut original:Option<f32>=None;
        let mut fade:Option<Fade>=None;
        let mut restore_at:Option<Instant>=None;
        let mut next_scan=Instant::now();
        let mut next_status=Instant::now();
        let mut prev_playing=false;
        loop {
            if shared.stop.load(Ordering::Relaxed) { break; }
            let cfg=shared.settings.lock().unwrap().clone();
            let playing=shared.playing.load(Ordering::Relaxed) && cfg.enabled;
            let manual_duck=shared.manual_duck.swap(false,Ordering::Relaxed);
            let manual_restore=shared.manual_restore.swap(false,Ordering::Relaxed);
            if session.is_none() && Instant::now()>=next_scan {
                session=find_discord(&mut sys);
                next_scan=Instant::now()+Duration::from_secs(2);
            }
            // Clone the COM handle so `session` can safely be cleared after an audio API error.
            // The clone is released at the end of this iteration.
            if let Some(vol)=session.clone() {
                let current=unsafe { vol.GetMasterVolume() };
                if let Ok(current)=current {
                    if (playing && !prev_playing) || manual_duck {
                        if original.is_none() { original=Some(current); }
                        let target=(cfg.target_volume as f32/100.0).min(original.unwrap_or(current));
                        fade=Some(Fade { from:current,to:target,started:Instant::now(),millis:cfg.fade_down as u64 });
                        restore_at=None;
                        if cfg.sound_enabled { play_ping(false,cfg.sound_volume); }
                    }
                    if !playing && prev_playing { restore_at=Some(Instant::now()+Duration::from_secs(cfg.restore_delay as u64)); }
                    if playing { restore_at=None; }
                    if manual_restore { restore_at=Some(Instant::now()); }
                    if restore_at.is_some_and(|time|Instant::now()>=time) {
                        restore_at=None;
                        if let Some(to)=original { fade=Some(Fade { from:current,to,started:Instant::now(),millis:cfg.fade_up as u64 }); if cfg.sound_enabled { play_ping(true,cfg.sound_volume); } }
                    }
                    if let Some(f)=&fade {
                        let (value,done)=f.sample();
                        if unsafe { vol.SetMasterVolume(value,std::ptr::null()) }.is_err() {
                            session=None; fade=None; original=None; next_scan=Instant::now()+Duration::from_secs(1);
                        } else if done {
                            let returning=original.is_some_and(|x|(x-f.to).abs()<0.0001);
                            fade=None;
                            if returning { original=None; }
                        }
                    }
                    if next_status<=Instant::now() {
                        let title=if !cfg.enabled { "Automation disabled" } else if playing { "Playing a map" } else if restore_at.is_some() { "Map ended" } else { "Monitoring" };
                        let detail=if !shared.reachable.load(Ordering::Relaxed) { "Waiting for tosu..." } else if playing { "Discord volume lowered" } else { "Ready" };
                        shared.set_status(title,detail,unsafe {vol.GetMasterVolume().ok()});
                    }
                } else { session=None; fade=None; original=None; }
            } else if next_status<=Instant::now() {
                shared.set_status("Discord not found","Launch Discord desktop",None);
            }
            if next_status<=Instant::now() { next_status=Instant::now()+Duration::from_millis(250); }
            prev_playing=playing;
            thread::sleep(Duration::from_millis(15));
        }
        if let (Some(vol),Some(value))=(session.as_ref(),original) { unsafe { let _=vol.SetMasterVolume(value,std::ptr::null()); } }
        unsafe { CoUninitialize(); }
    }

    pub fn run() -> Result<(),Box<dyn std::error::Error>> {
        let cfg=read_settings();
        let ui=App::new()?;
        push_ui(&ui,&cfg);
        let shared=Arc::new(Shared::new(cfg));
        {
            let w=ui.as_weak();let s=shared.clone();
            ui.on_settings_changed(move || { if let Some(ui)=w.upgrade() { pull_ui(&ui,&s); } });
        }
        { let s=shared.clone(); ui.on_preview_duck(move || { s.manual_duck.store(true,Ordering::Relaxed); }); }
        { let s=shared.clone(); ui.on_preview_restore(move || { s.manual_restore.store(true,Ordering::Relaxed); }); }
        { let s=shared.clone(); ui.on_preview_ping(move |high| {
            let cfg=s.settings.lock().unwrap().clone();
            thread::spawn(move || play_ping(high,cfg.sound_volume));
        }); }
        { let w=ui.as_weak();let s=shared.clone(); ui.on_pick_color(move |kind| {
            if let Some(ui)=w.upgrade() {
                let c=s.settings.lock().unwrap().theme.clone();
                let initial=match kind {0=>c.accent.as_str(),1=>c.background.as_str(),2=>c.panel.as_str(),_=>return};
                if let Some(new_color)=pick_windows_color(initial) {
                    match kind {0=>ui.set_accent_hex(new_color.into()),1=>ui.set_background_hex(new_color.into()),2=>ui.set_panel_hex(new_color.into()),_=>{}}
                    pull_ui(&ui,&s);
                }
            }
        }); }
        { let w=ui.as_weak(); ui.on_quit_app(move || { if let Some(ui)=w.upgrade(){ let _=ui.hide(); slint::quit_event_loop().ok(); } }); }
        let timer=slint::Timer::default();
        { let w=ui.as_weak();let s=shared.clone();
          timer.start(slint::TimerMode::Repeated,Duration::from_millis(100),move || {
            if let Some(ui)=w.upgrade() {
                let current=s.status.lock().unwrap().clone();
                ui.set_status(SharedString::from(current.title));ui.set_detail(SharedString::from(current.detail));ui.set_discord_volume(SharedString::from(current.volume));
            }
          });
        }
        let d=shared.clone();let detector_thread=thread::spawn(move ||detector(d));
        let a=shared.clone();let audio_thread=thread::spawn(move ||audio_worker(a));
        let result=ui.run();
        shared.stop.store(true,Ordering::Relaxed);
        let _=detector_thread.join(); let _=audio_thread.join();
        result?;
        Ok(())
    }
}
#[cfg(windows)]
fn main() { if let Err(e)=win::run() { eprintln!("osu! Focus: {e}"); } }
