@echo off
setlocal
cd /d "%~dp0"
where cargo >nul 2>nul || (echo Install Rust from https://rustup.rs/ & pause & exit /b 1)
cargo build --release
if errorlevel 1 (echo Build failed. & pause & exit /b 1)
echo Build complete: target\release\osu-focus.exe
pause
