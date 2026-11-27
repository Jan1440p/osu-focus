# osu-focus
A lightweight Windows utility that automatically lowers Discord's volume while playing osu!lazer, featuring smooth volume transitions and subtle audio notifications. Requires tosu.

# osu! Focus

Play without distractions.

osu! Focus is a Windows utility that automatically lowers Discord's volume while you're playing a beatmap in osu!lazer and restores it when you're finished.

## Features

- Automatic gameplay detection through tosu.
- Adjustable Discord volume during gameplay.
- Smooth volume fade-in and fade-out.
- Configurable volume restoration delay.
- Low-pitched notification when lowering volume.
- High-pitched notification when restoring volume.
- Adjustable notification volume.
- Modern osu!lazer-inspired dark interface.
- System tray support.
- Automatically saved settings.
- Standalone executable — no Python installation required.

## Requirements

- Windows 10 or 11
- osu!lazer
- Discord desktop application
- [tosu](https://github.com/tosuapp/tosu/releases/latest)

## Installation

1. Download osu! Focus from the Releases section.
2. Download and launch tosu.
3. Launch `osu! Focus.exe`.
4. Configure your preferred volume and fade settings.
5. Enable automation and start playing!

## How it works

osu! Focus monitors gameplay through tosu's local API on port `24050` and adjusts Discord's audio session using the Windows Core Audio API.

When a beatmap starts, Discord's volume smoothly decreases to your configured level. Once gameplay ends, the application waits for the configured delay before restoring the original volume.

Other applications and your Windows master volume remain unaffected.

## Default settings

| Setting | Default |
|---|---|
| Gameplay volume | 10% |
| Fade down | 400 ms |
| Fade up | 600 ms |
| Restore delay | 3 seconds |
| Notification volume | 8% |

## Important

tosu must be running in the background for gameplay detection to work. Make sure its API is available on the default port, `24050`.

## Credits

- [tosu](https://github.com/tosuapp/tosu) — Gameplay detection
- [Pycaw](https://github.com/AndreMiras/pycaw) — Windows audio control
- PySide6 — Desktop interface
- PyInstaller — Executable packaging

This is an unofficial community project and is not affiliated with osu!, ppy or Discord.
