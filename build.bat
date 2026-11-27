@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || goto fail
)
".venv\Scripts\python.exe" -m pip install PySide6 pycaw comtypes psutil pyinstaller || goto fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name "osu! Focus" --icon focus.ico --add-data "focus.ico;." --collect-submodules pycaw --collect-submodules comtypes main.py || goto fail
echo Build complete: dist\osu! Focus.exe
pause
exit /b 0
:fail
echo Build failed. See the error above.
pause
exit /b 1
