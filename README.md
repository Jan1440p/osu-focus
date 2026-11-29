# osu! Focus

Play without distractions. A Windows utility that automatically lowers Discord's volume during osu!lazer gameplay and restores it afterwards.

## Features

- Gameplay detection via tosu
- Adjustable Discord volume, fade durations and restore delay
- Low and high-pitched notification sounds with adjustable volume
- Dark interface, polished pill sliders and clean spin boxes and checkboxes
- Separate Appearance page with live accent, background and panel color customization
- Header logo follows the selected accent color automatically
- Custom icon and system tray support
- Locally saved settings

## Installation

1. Download `osu! Focus.exe` from this repository's Releases section.
2. Download and launch [tosu](https://github.com/tosuapp/tosu/releases/latest).
3. Launch osu! Focus and enable automation.

**tosu must be running separately on port 24050.** It is not bundled. The standalone EXE does not require Python. Windows 10/11, osu!lazer and Discord desktop are required.

## Defaults

| Setting | Default |
| --- | --- |
| Gameplay volume | 10% |
| Fade down | 400 ms |
| Fade up | 600 ms |
| Restore delay | 3 seconds |
| Notification volume | 8% |

## Run from source or build

Install Python 3.10+ on Windows, then run `run.bat` to launch from source or `build.bat` to compile the standalone executable. The build output is `dist/osu! Focus.exe`.

## Credits

- [tosu](https://github.com/tosuapp/tosu) — gameplay detection
- [Pycaw](https://github.com/AndreMiras/pycaw) — Windows audio control
- PySide6 — GUI
- PyInstaller — packaging

Unofficial community project; not affiliated with osu!, ppy or Discord. Third-party dependencies retain their own licenses.
