@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 goto :use_py
where python >nul 2>nul
if not errorlevel 1 goto :use_python
echo Python 3.10 or later is required. Install it from https://www.python.org/downloads/ and try again.
pause
exit /b 1
:use_py
py -3 "%~dp0app\delete_all.py"
set "RESULT=%ERRORLEVEL%"
goto :done
:use_python
python "%~dp0app\delete_all.py"
set "RESULT=%ERRORLEVEL%"
:done
pause
exit /b %RESULT%
