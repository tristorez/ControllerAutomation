@echo off
rem Month-end tool: double-click to start. It opens in your web browser.
rem The first start installs the tool for you, which takes a few minutes. After that it starts in
rem a few seconds from the Month-end tool icon on the desktop, and this window closes by itself.
rem
rem What this file does: it finds uv, the installer that comes in Tool files (or one already on
rem this computer), and has it download Python from github.com the first time. Then it hands
rem over to monthend\launcher.py, the same on Windows and on a Mac, which copies the tool into
rem %LOCALAPPDATA%\MonthEndTool, has uv install the tool's parts from pypi.org, and starts it.
rem It runs no installer script from the internet, and asks no questions.
rem No ( ) blocks below use a folder's name: a name with brackets in it would break them.
setlocal
title Month-end tool
set "HERE=%~dp0"

rem The download keeps everything but this file in "Tool files"; a copy someone works on has it alongside.
if exist "%HERE%Tool files\pyproject.toml" goto :zipped
if exist "%HERE%pyproject.toml" goto :inplace
goto :notunzipped
:zipped
set "TOOL=%HERE%Tool files"
set "INSTALL=--install"
goto :found
:inplace
set "TOOL=%HERE:~0,-1%"
set "INSTALL="
:found

rem Windows 10 or later, 64-bit.
if /I "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 goto :thirtytwo
set "WINMAJOR="
for /f "tokens=2 delims=[]" %%v in ('ver') do for /f "tokens=2" %%n in ("%%v") do for /f "delims=." %%m in ("%%n") do set "WINMAJOR=%%m"
if defined WINMAJOR if %WINMAJOR% LSS 10 goto :oldwindows

rem Never borrow another Python environment.
set "VIRTUAL_ENV="
rem Use the certificates Windows already trusts (needed behind a company network filter).
set "UV_SYSTEM_CERTS=1"
set "UV_NATIVE_TLS=1"
set "UV_LINK_MODE=copy"
set "PYTHONUTF8=1"
set "PYVER="
for /f "usebackq delims=" %%v in ("%TOOL%\.python-version") do if not defined PYVER set "PYVER=%%v"
if not defined PYVER set "PYVER=3.13"
rem On an ARM computer, use the standard Intel/AMD build of Python: every part it needs is published for that.
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PYVER=cpython-%PYVER%-windows-x86_64-none"
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "UV_PYTHON=%PYVER%"

rem This computer's proxy, if it has one: uv only reads it from the environment.
if defined HTTPS_PROXY goto :proxydone
set "PROXYON="
for /f "tokens=3" %%v in ('reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable 2^>nul ^| find "ProxyEnable"') do set "PROXYON=%%v"
if not "%PROXYON%"=="0x1" goto :proxydone
for /f "delims=" %%p in ('powershell -NoProfile -NonInteractive -Command "$s=(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings').ProxyServer; if ($s -match 'https=([^;]+)') {$s=$Matches[1]} elseif ($s -match '=') {$s=($s -split ';' | Where-Object {$_ -like 'http=*'}) -replace '^http=',''}; if ($s) {if ($s -notmatch '://') {$s='http://'+$s}; $s}" 2^>nul') do set "HTTPS_PROXY=%%p"
if defined HTTPS_PROXY set "HTTP_PROXY=%HTTPS_PROXY%"
if defined HTTPS_PROXY set "NO_PROXY=127.0.0.1,localhost"
:proxydone

rem uv installs Python and the tool's parts: the copy that comes with the tool, or one already here.
set "UV="
if exist "%TOOL%\uv\uv.exe" set "UV=%TOOL%\uv\uv.exe"
if defined UV goto :haveuv
for %%u in (uv.exe) do set "UV=%%~$PATH:u"
if defined UV goto :haveuv
if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV=%USERPROFILE%\.local\bin\uv.exe"
if not defined UV goto :nouv
:haveuv

rem What uv says is kept in python-install.log, in the logs the tool keeps. If that folder cannot be
rem made or written to, it goes to nul: a log that cannot be written must not stop uv from running.
set "LOGS=%LOCALAPPDATA%\MonthEndTool\logs"
if defined MONTHEND_SETTINGS_FOLDER set "LOGS=%MONTHEND_SETTINGS_FOLDER%\logs"
if not exist "%LOGS%\" mkdir "%LOGS%" >nul 2>nul
set "PYLOG=nul"
if exist "%LOGS%\" set "PYLOG=%LOGS%\python-install.log"
type nul 2>nul >"%PYLOG%" || set "PYLOG=nul"

rem First, that uv runs at all: security software or a company rule can stop it.
"%UV%" --version >>"%PYLOG%" 2>&1
if errorlevel 1 goto :blocked

rem Python itself, then the tool's own start, which does the rest.
"%UV%" python install --no-bin --no-registry --quiet "%PYVER%" >>"%PYLOG%" 2>&1
if errorlevel 1 goto :nopython
"%UV%" run --no-project --no-config --managed-python --python "%PYVER%" --quiet -- python "%TOOL%\monthend\launcher.py" start --uv "%UV%" %INSTALL% %1
set "STATUS=%ERRORLEVEL%"
if "%STATUS%"=="0" exit /b 0
if "%STATUS%"=="3" goto :stopped
echo.
echo The tool could not start. Send whoever supports the tool the lines above, or the file
echo "%LOCALAPPDATA%\MonthEndTool\logs\start.log"
goto :wait

:stopped
rem The launcher has said what to do.
goto :wait

:notunzipped
echo.
echo The tool has to be unzipped before it can start. Close this window, right-click the
echo Month-end tool zip and choose Extract All, then open the new folder and double-click
echo Start month-end tool there.
goto :wait

:thirtytwo
echo.
echo The month-end tool needs 64-bit Windows, and this computer runs 32-bit Windows.
echo Ask IT to set up the tool on a 64-bit Windows computer.
goto :wait

:oldwindows
echo.
echo The month-end tool needs Windows 10 or later. Ask IT to update this computer.
goto :wait

:nouv
echo.
echo This copy of the tool does not come with uv, the installer it needs. Use the Month-end
echo tool for Windows zip, which has everything in it, or install uv
echo (https://docs.astral.sh/uv/) and start the tool again.
goto :wait

:nopython
echo.
echo The first start needs the internet to download what the tool runs on (about 25 MB).
echo Check that this computer is connected and start the tool again. On a company network, IT
echo may need to allow github.com, pypi.org and files.pythonhosted.org.
if "%PYLOG%"=="nul" goto :wait
echo If it is connected, send "%PYLOG%".
goto :wait

:blocked
echo.
echo Something on this computer is stopping the tool's installer (uv.exe, in Tool files) from
echo running, often security software or a company rule. Ask IT to allow the month-end tool,
echo and show them this message.
goto :wait

:wait
echo.
pause
exit /b 1
