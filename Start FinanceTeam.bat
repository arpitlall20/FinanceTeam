@echo off
setlocal
title FinanceTeam
rem Run from a temporary copy, so updating this file with "git pull" can't disturb it mid-run
if "%FT_FROM_TEMP%"=="1" goto :fromtemp
set "FT_HOME=%~dp0"
set "FT_FROM_TEMP=1"
copy /y "%~f0" "%TEMP%\start-financeteam.bat" >nul
"%TEMP%\start-financeteam.bat"
:fromtemp
cd /d "%FT_HOME%"

echo.
echo  ===============================
echo    FinanceTeam - Control Centre
echo  ===============================
echo.

rem ---- 1. Find Python -------------------------------------------------
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY goto :nopython

rem ---- 2. First run: create the environment and install ----------------
if exist ".venv\Scripts\python.exe" goto :haveenv
echo  First run - setting things up. This takes a minute...
%PY% -m venv .venv
if errorlevel 1 goto :fail
:haveenv
call ".venv\Scripts\activate.bat"

rem ---- 3. Get the latest version (skipped quietly if offline or edited) --
git pull --ff-only >nul 2>nul

rem (Re)install when first run or when the project's requirements changed
if not exist ".venv\Scripts\financeteam.exe" goto :install
if not exist ".venv\pyproject.installed" goto :install
fc /b "pyproject.toml" ".venv\pyproject.installed" >nul 2>nul
if errorlevel 1 goto :install
goto :installed
:install
echo  Installing / updating FinanceTeam...
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e ".[anthropic,mcp]"
if errorlevel 1 goto :fail
copy /y "pyproject.toml" ".venv\pyproject.installed" >nul
:installed

rem ---- 4. Claude if an API key is in .env, otherwise demo mode -----------
set "MODE=--provider mock"
if not exist ".env" goto :showmode
findstr /r /c:"^ANTHROPIC_API_KEY=." ".env" >nul 2>nul && set "MODE="
:showmode
if defined MODE echo  No Claude API key in .env - starting in DEMO mode with the offline mock model.
if not defined MODE echo  Starting with Claude.
echo.
echo  Your browser will open at http://127.0.0.1:8000
echo  Keep this window open while you use it. Close it to stop FinanceTeam.
echo.

rem ---- 5. Start the web app (opens the browser) -------------------------
financeteam %MODE% web
echo.
echo  FinanceTeam stopped.
pause
exit /b 0

:nopython
echo  Python was not found.
echo  Install Python 3.10 or newer from https://www.python.org/downloads/
echo  and tick "Add python.exe to PATH" during setup. Then double-click this file again.
pause
exit /b 1

:fail
echo.
echo  Something went wrong - see the messages above.
echo  Tip: delete the .venv folder and double-click this file again to reinstall.
pause
exit /b 1
