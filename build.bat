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

rem Skip UPX to avoid Windows Defender false positives and slower cold-start extraction.
rem Exclude unused heavy Pillow C extensions (avif, imagingft, imagingcms) and unused stdlib/build modules.
".venv\Scripts\pyinstaller.exe" --noconfirm --clean --noconsole --onefile --noupx --name "YT-Sniper" ^
    --icon="%~dp0assets\yt_sniper.ico" ^
    --add-data "%~dp0assets\yt_sniper.ico;assets" ^
    --add-data "%~dp0assets\journal.ico;assets" ^
    --add-data "%~dp0assets\splash.png;assets" ^
    --add-data "%~dp0assets\splash_light.png;assets" ^
    --add-data "%~dp0locales;locales" ^
    --hidden-import winrt.windows.applicationmodel.datatransfer ^
    --hidden-import winrt.windows.foundation ^
    --hidden-import winrt.windows.foundation.collections ^
    --hidden-import winrt.windows.storage.streams ^
    --collect-all customtkinter ^
    --exclude-module PIL._avif ^
    --exclude-module PIL.AvifImagePlugin ^
    --exclude-module PIL._imagingft ^
    --exclude-module PIL._imagingcms ^
    --exclude-module PIL.ImageCms ^
    --exclude-module setuptools ^
    --exclude-module pkg_resources ^
    --exclude-module distutils ^
    --exclude-module _distutils_hack ^
    --exclude-module pydoc ^
    --exclude-module pydoc_data ^
    --exclude-module _pyrepl ^
    --exclude-module unittest ^
    --exclude-module pytest ^
    --exclude-module tkinter.test ^
    --exclude-module lib2to3 ^
    --exclude-module numpy ^
    --exclude-module scipy ^
    --exclude-module matplotlib ^
    --exclude-module cv2 ^
    --distpath "." --workpath "build" --specpath "build" "main.py"
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    exit /b 1
)

echo.
echo Build complete: %~dp0YT-Sniper.exe
echo Place yt-dlp.exe and ffmpeg.exe in this folder or install them on your system PATH. Optional: cookies.txt.
endlocal
