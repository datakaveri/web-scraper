@echo off
rem One-time setup on Windows: three Python environments and their browsers. Needs Python 3.12 (py launcher).
cd /d "%~dp0"
rem Find Python 3.12: the py launcher first, then a uv-installed one, then python on PATH if it is 3.12.
set "PY="
py -3.12 -c "" >nul 2>&1 && set "PY=py -3.12"
if not defined PY for /f "delims=" %%p in ('uv python find 3.12 2^>nul') do set "PY="%%p""
if not defined PY python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python 3.12 was not found. Install it from https://www.python.org/downloads/release/python-31210/
  echo ^(tick "Add python.exe to PATH"^), or run:  uv python install 3.12
  goto :err
)
echo Using Python: %PY%
%PY% -m venv envs\main || goto :err
envs\main\Scripts\python.exe -m pip install -U pip -r requirements\main.txt || goto :err
envs\main\Scripts\python.exe -m playwright install chromium || goto :err
%PY% -m venv envs\crawl4ai || goto :err
envs\crawl4ai\Scripts\python.exe -m pip install -U pip -r requirements\crawl4ai.txt || goto :err
envs\crawl4ai\Scripts\crawl4ai-setup || goto :err
%PY% -m venv envs\scrapling || goto :err
envs\scrapling\Scripts\python.exe -m pip install -U pip -r requirements\scrapling.txt || goto :err
envs\scrapling\Scripts\scrapling install || goto :err
if not exist keys.env copy keys.env.example keys.env >nul
echo.
echo Setup done. Start with start.bat
pause
exit /b 0
:err
echo.
echo Setup failed at the step above.
pause
exit /b 1
