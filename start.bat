@echo off
rem Opens the Scraping Pipeline UI in your browser.
cd /d "%~dp0"
if not exist "envs\main\Scripts\python.exe" (
  echo The environments are not set up yet. Double-click setup.bat first ^(one time, 5-15 minutes^).
  pause
  exit /b 1
)
cd app
"..\envs\main\Scripts\python.exe" app.py
pause
