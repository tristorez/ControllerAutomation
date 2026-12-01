@echo off
rem Month-end tool: double-click to start. It opens in your web browser.
rem Keep this window open while you use the tool; close it to stop.
setlocal
cd /d "%~dp0"
title Month-end tool

rem Never borrow another Python environment.
set "VIRTUAL_ENV="
rem Use the certificates Windows already trusts (needed behind a company network filter).
set "UV_SYSTEM_CERTS=1"
set "UV_NATIVE_TLS=1"
rem Keep the tool's own Python files out of this folder, which may be on OneDrive or a shared drive.
set "UV_PROJECT_ENVIRONMENT=%LOCALAPPDATA%\MonthEndTool\venv"
set "UV_LINK_MODE=copy"
set "PYTHONUTF8=1"
rem On an ARM computer, use the standard Intel/AMD build of Python: every part it needs is published for that.
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "UV_PYTHON=cpython-3.13-windows-x86_64-none"

where uv >nul 2>nul
if errorlevel 1 if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 goto :needuv
goto :start

:needuv
echo This tool needs "uv", a free installer from Astral (astral.sh), to set itself up.
choice /C YN /M "Install it now"
if errorlevel 2 goto :nouv
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 goto :nouv

:start
echo.
echo Starting the month-end tool.
echo The first start downloads what it needs (about 250 MB) and can take a few minutes.
echo After that it starts in a few seconds. Your browser will open by itself.
echo.
rem Install (or check) everything, including the built-in text recognition (OCR) for scans
rem and photos. Where that cannot install, start without it rather than not at all.
uv sync --frozen --no-dev --extra ocr
if errorlevel 1 goto :withoutocr
goto :run

:withoutocr
echo.
echo The built-in text recognition for scans and photos could not be installed on this
echo computer, so the tool will start without it. Typed PDFs and spreadsheets are read as
echo usual. docs\HANDOVER.md says how to read scans and photos too.
echo.
uv sync --frozen --no-dev
if errorlevel 1 goto :noinstall

:run
uv run --frozen --no-sync --no-dev streamlit run app\ui.py
if errorlevel 1 (
  echo.
  echo The tool stopped with an error. The lines above say why.
  echo docs\HANDOVER.md has a section on what to check.
  pause
)
exit /b

:noinstall
echo.
echo The tool could not be installed. The lines above say why.
echo docs\HANDOVER.md has a section on what to check.
pause
exit /b 1

:nouv
echo.
echo uv is not installed. docs\HANDOVER.md explains how to install it by hand.
pause
exit /b 1
