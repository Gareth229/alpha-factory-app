@echo off
rem Streamlit Alpha Factory - desktop launcher (the desktop icon points here).
rem Starts the engine minimised if it isn't running, then opens the app in its own window (no browser tabs).
setlocal
cd /d "%~dp0"
set "URL=http://localhost:8501"
call :isup
if not errorlevel 1 goto open
set "STREAMLIT_SERVER_HEADLESS=true"
start "Alpha Factory engine (keep open)" /min cmd /c "%~dp0start.bat"
echo Starting Alpha Factory...
for /l %%i in (1,1,300) do (
  call :isup && goto open
  timeout /t 1 /nobreak >nul
)
echo The engine did not start. Open "Alpha Factory engine" in the taskbar to see why.
pause
exit /b 1

:open
set "B="
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "B=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not defined B if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "B=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not defined B if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "B=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined B if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "B=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if defined B (
  start "" "%B%" --app=%URL% --window-size=1440,900
) else (
  start "" %URL%
)
exit /b 0

:isup
powershell -NoProfile -ExecutionPolicy Bypass -Command "try{$c=New-Object Net.Sockets.TcpClient;$c.Connect('127.0.0.1',8501);$c.Close();exit 0}catch{exit 1}" >nul 2>&1
exit /b %errorlevel%
