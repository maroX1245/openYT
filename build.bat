@echo off
REM TubeDesk Windows x64 release build (portable ZIP + Inno Setup installer).
setlocal EnableExtensions
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python 3.11 or newer was not found. Install 64-bit Python from https://python.org.
  goto :fail
)
python -c "import struct,sys; sys.exit(0 if sys.version_info >= (3,11) and struct.calcsize('P') == 8 else 1)"
if errorlevel 1 (
  echo [ERROR] TubeDesk packaging requires 64-bit Python 3.11 or newer.
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/7] Creating virtual environment...
  python -m venv .venv
  if errorlevel 1 goto :fail
)

echo [2/7] Installing runtime and build dependencies...
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%PY%" -m pip install -r requirements-dev.txt
if errorlevel 1 goto :fail
for /f %%V in ('"%PY%" -c "from tubedesk.utils import APP_VERSION; print(APP_VERSION)"') do set "APP_VERSION=%%V"
if not defined APP_VERSION (
  echo [ERROR] Could not determine the TubeDesk source version.
  goto :fail
)

echo [3/7] Downloading and verifying mpv, FFmpeg, and FFprobe...
"%PY%" scripts\fetch_deps.py packaging
if errorlevel 1 goto :fail

for %%F in (ffmpeg.exe ffprobe.exe DEPENDENCY_SOURCES.txt) do (
  if not exist "packaging\%%F" (
    echo [ERROR] Required Windows runtime dependency missing: packaging\%%F
    goto :fail
  )
)
where /r "packaging\mpv-runtime" mpv-2.dll >nul 2>nul
if errorlevel 1 where /r "packaging\mpv-runtime" libmpv-2.dll >nul 2>nul
if errorlevel 1 (
  echo [ERROR] The packaged mpv runtime DLL was not found under packaging\mpv-runtime.
  goto :fail
)

echo [4/7] Running automated tests...
"%PY%" -m pytest -q
if errorlevel 1 goto :fail

echo [5/7] Building the application with PyInstaller...
"%PY%" -m PyInstaller TubeDesk.spec --noconfirm --clean
if errorlevel 1 goto :fail
if not exist "dist\TubeDesk\TubeDesk.exe" (
  echo [ERROR] PyInstaller output was not created.
  goto :fail
)

for %%F in (ffmpeg.exe ffprobe.exe) do (
  if not exist "dist\TubeDesk\_internal\%%F" if not exist "dist\TubeDesk\%%F" (
    echo [ERROR] Packaged runtime dependency missing: %%F
    goto :fail
  )
)
where /r "dist\TubeDesk" mpv-2.dll >nul 2>nul
if errorlevel 1 where /r "dist\TubeDesk" libmpv-2.dll >nul 2>nul
if errorlevel 1 (
  echo [ERROR] The packaged libmpv runtime DLL was not found.
  goto :fail
)

echo [6/7] Creating the portable ZIP...
if not exist "dist\artifacts" mkdir "dist\artifacts"
if exist "dist\artifacts\TubeDesk-%APP_VERSION%-win64-portable.zip" del /q "dist\artifacts\TubeDesk-%APP_VERSION%-win64-portable.zip"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\TubeDesk\*' -DestinationPath 'dist\artifacts\TubeDesk-%APP_VERSION%-win64-portable.zip' -Force"
if errorlevel 1 goto :fail

echo [7/7] Creating the Windows installer...
where ISCC.exe >nul 2>nul
if errorlevel 1 (
  if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  ) else if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" (
    set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
  ) else (
    echo [ERROR] Inno Setup 6 is required. Install it from https://jrsoftware.org/isinfo.php and rerun build.bat.
    goto :fail
  )
) else (
  set "ISCC=ISCC.exe"
)
"%ISCC%" /DAppVersion=%APP_VERSION% installer\TubeDesk.iss
if errorlevel 1 goto :fail

 echo.
echo ============================================================
echo  BUILD COMPLETE
echo  Portable: dist\artifacts\TubeDesk-%APP_VERSION%-win64-portable.zip
echo  Installer: dist\installer\TubeDesk-Setup-%APP_VERSION%-win64.exe
echo  App: dist\TubeDesk\TubeDesk.exe
echo ============================================================
goto :done

:fail
echo.
echo [ERROR] TubeDesk build failed. See the message above and correct the issue.
exit /b 1

:done
pause
exit /b 0
