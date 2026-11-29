# osu! Focus v2 (Rust + Slint)

Windows 10/11 application that automatically lowers the Discord desktop app volume during osu!lazer gameplay, then restores it when gameplay ends.

The Rust v2 implementation uses a background tosu polling worker and a Windows Core Audio worker so that HTTP/audio tasks do not block the Slint UI.

## Requirements

- Windows 10/11
- [Rust](https://rustup.rs/) with the MSVC toolchain and Visual Studio C++ Build Tools, for building
- [tosu](https://github.com/tosuapp/tosu/releases) running separately on `127.0.0.1:24050`
- osu!lazer and Discord desktop

## Build

In this `rust-v2` directory, run `build.bat`, or:

```powershell
cargo build --release
```

The executable will be at `target/release/osu-focus.exe`. The app uses `settings.json` beside the EXE.

## Features

- Automatic gameplay detection, adjustable Discord ducking level, fade-down/up and restore delay
- Notification pings with preview controls
- Color presets, Windows color picker, custom HEX input and contrast-aware theme buttons
- Five-bar header, window and taskbar logo with transparent exterior
- Separate Appearance page

## Notes

The taskbar/window icon is a static pink five-bar logo. UI control accents follow the theme.

**Known limitation:** System tray minimization/close-to-tray is not yet implemented for the Rust v2 app, even though a setting is present. Closing the window exits the app. Keep the stable Python v1 application available as a fallback.

No Windows EXE is included here. Build and runtime verification happen on Windows.
