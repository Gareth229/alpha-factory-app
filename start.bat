@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Streamlit Alpha Factory

echo.
echo  Streamlit Alpha Factory
echo  -----------------------
echo  Checking this computer...

rem ===== 1. find a working Python 3.10+ (Anaconda, py launcher, PATH, or the one this app installed) =====
set "PY="
for %%P in ("%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\miniconda3\python.exe" "%ProgramData%\anaconda3\python.exe" "%ProgramData%\miniconda3\python.exe" "%LOCALAPPDATA%\anaconda3\python.exe" "%LOCALAPPDATA%\miniconda3\python.exe") do (
    if not defined PY if exist %%P call :tryPy "%%~P"
)
if not defined PY call :tryPy py -3
if not defined PY call :tryPy python
if not defined PY call :tryPy python3

rem ===== 2. no Python: install uv (a small, signed installer from Astral) and let it fetch Python 3.12 =====
set "UV="
where uv >nul 2>nul && set "UV=uv"
if not defined UV if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV=%USERPROFILE%\.local\bin\uv.exe"
if defined PY goto :havePy
if exist ".venv\Scripts\python.exe" goto :havePy
if not defined UV echo  Python was not found. Downloading uv, which installs Python for this app only...
if not defined UV powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
if not defined UV if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV=%USERPROFILE%\.local\bin\uv.exe"
if not defined UV goto :noPython
echo  Installing Python 3.12 into this folder's .venv. One time only, about 1 minute...
"%UV%" venv .venv --python 3.12 --seed
if errorlevel 1 goto :noPython
:havePy

rem ===== 3. private environment in .venv =====
set "RUNPY=.venv\Scripts\python.exe"
if not exist "%RUNPY%" (
    echo  First run: creating a private Python environment. This takes 1-3 minutes...
    %PY% -m venv .venv
    if errorlevel 1 goto :noPython
)
rem Some Anaconda installs make venvs that can't load ssl/sqlite. Fall back to that Python itself.
"%RUNPY%" -c "import ssl, sqlite3" >nul 2>nul
if errorlevel 1 (
    if not defined PY goto :noPython
    echo  The private environment can't load ssl/sqlite here; using your Python directly.
    set "RUNPY=%PY%"
)

:run
rem ===== 4. packages: check they import; install or repair only when something is missing =====
set "NEEDINSTALL="
if not exist ".venv\installed.ok" set "NEEDINSTALL=1"
%RUNPY% -c "import streamlit, requests, pandas, keyring, anthropic" >nul 2>nul
if errorlevel 1 set "NEEDINSTALL=1"
if defined NEEDINSTALL (
    echo  Installing the app's packages. This takes 1-3 minutes the first time...
    %RUNPY% -m pip install --disable-pip-version-check -q -r requirements.txt
    if errorlevel 1 (
        if defined UV "%UV%" pip install --python %RUNPY% -r requirements.txt
    )
    %RUNPY% -c "import streamlit, requests, pandas, keyring" >nul 2>nul
    if errorlevel 1 (
        echo.
        echo  Package install failed. Check your internet connection and run start.bat again.
        pause
        exit /b 1
    )
    if not exist ".venv" mkdir ".venv"
    echo ok> ".venv\installed.ok"
)

echo.
echo  Ready. Your browser opens at http://localhost:8501
echo  Keep THIS window open while you work. Closing it stops the app
echo  (sims already sent to BRAIN keep running on BRAIN).
echo.
%RUNPY% -m streamlit run app.py
if "%errorlevel%"=="3" (
    echo  Restarting...
    goto run
)
pause
exit /b 0

rem ===== helpers =====
:tryPy
rem %* is a Python command; accept it only if it runs and is 3.10 or newer (skips the Microsoft Store stub).
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set PY=%*
exit /b 0

:noPython
echo.
echo  Could not find or install Python automatically.
echo  Install Python 3.12 from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),
echo  or Anaconda, then run start.bat again.
pause
exit /b 1
