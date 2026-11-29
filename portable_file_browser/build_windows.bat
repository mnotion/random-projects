@echo off
setlocal EnableExtensions
title Portable File Browser - Build
pushd "%~dp0" || exit /b 1

set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PIP_DEFAULT_TIMEOUT=30"
set "PIP_RETRIES=1"

echo [1/8] Checking Python...
where py >nul 2>nul
if not errorlevel 1 (
    set "PYTHON=py -3"
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo ERROR: Python 3 is required on the build computer only.
        echo Install Python 3 and rerun this script.
        goto :failed
    )
    set "PYTHON=python"
)

echo [2/8] Creating build environment...
if not exist ".venv-build\Scripts\python.exe" (
    %PYTHON% -m venv .venv-build
    if errorlevel 1 goto :failed
)

echo [3/8] Installing build dependencies...
call ".venv-build\Scripts\python.exe" -m pip install --disable-pip-version-check --timeout 30 --retries 1 -r requirements-build.txt
if errorlevel 1 goto :failed

echo [4/8] Generating FB icon...
call ".venv-build\Scripts\python.exe" make_icon.py
if errorlevel 1 goto :failed
if not exist "FileBrowse.ico" (
    echo ERROR: FileBrowse.ico was not created.
    goto :failed
)

echo [5/8] Checking generated icon file...
for %%I in ("FileBrowse.ico") do if %%~zI LSS 4096 (
    echo ERROR: FileBrowse.ico is unexpectedly small.
    goto :failed
)
echo Icon: "%CD%\FileBrowse.ico"

echo [6/8] Running tests...
call ".venv-build\Scripts\python.exe" -u -m unittest discover -s tests -v
if errorlevel 1 goto :failed

echo [7/8] Removing stale build output...
if exist "dist\FileBrowse.exe" del /f /q "dist\FileBrowse.exe"
if exist "dist\FileBrowser.exe" del /f /q "dist\FileBrowser.exe"
if exist "build" rmdir /s /q "build"
if exist "FileBrowse.spec" del /f /q "FileBrowse.spec"

echo [8/8] Packaging with embedded FB icon...
call ".venv-build\Scripts\python.exe" -u -m PyInstaller --noconfirm --clean --onefile --windowed --name FileBrowse --icon "%CD%\FileBrowse.ico" --add-data "%CD%\FileBrowse.ico;." --hidden-import=win32com.client --hidden-import=pythoncom --hidden-import=pywintypes --distpath "%CD%\dist" --workpath "%CD%\build" app.py
if errorlevel 1 goto :failed
if not exist "dist\FileBrowse.exe" (
    echo ERROR: PyInstaller did not create dist\FileBrowse.exe.
    goto :failed
)

if not exist "dist\stuff\backups" mkdir "dist\stuff\backups"
if errorlevel 1 goto :failed

echo.
echo SUCCESS: "%CD%\dist\FileBrowse.exe"
echo The executable has a new filename to avoid Windows Explorer's old icon cache.
echo The FB icon is embedded in the executable resources.
echo Keep the stuff folder beside FileBrowse.exe when moving files/backups.
echo The EXE does not require Python on the target PC.
popd
echo.
pause
exit /b 0

:failed
echo.
echo BUILD FAILED (error %errorlevel%).
echo Check the error messages above. Build output is in the "build" folder.
popd
echo.
pause
exit /b 1
