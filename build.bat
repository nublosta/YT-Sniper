@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pyinstaller.exe" (
    echo [ERROR] .venv\Scripts\pyinstaller.exe not found.
    echo Create the virtual environment and install dependencies first:
    echo     python -m venv .venv
    echo     .venv\Scripts\python.exe -m pip install -r requirements.txt
    exit /b 1
)

".venv\Scripts\pyinstaller.exe" --noconfirm --clean --noconsole --onefile --name "YT-Sniper" --icon="%~dp0assets\yt_sniper.ico" --add-data "%~dp0assets\yt_sniper.ico;assets" --add-data "%~dp0assets\journal.ico;assets" --add-data "%~dp0assets\splash.png;assets" --add-data "%~dp0locales;locales" --hidden-import winrt.windows.applicationmodel.datatransfer --hidden-import winrt.windows.foundation --hidden-import winrt.windows.foundation.collections --hidden-import winrt.windows.storage.streams --collect-all customtkinter --distpath "." --workpath "build" --specpath "build" "main.py"
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    exit /b 1
)

echo.
echo Build complete: %~dp0YT-Sniper.exe
echo Place yt-dlp.exe and ffmpeg.exe in this folder or install them on your system PATH. Optional: cookies.txt.
endlocal
