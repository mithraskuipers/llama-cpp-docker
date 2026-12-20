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
rem app\run.py performs the shared update check for both platform launchers.
py -3 "%~dp0app\run.py" %*
set "RESULT=%ERRORLEVEL%"
goto :done
:use_python
python "%~dp0app\run.py" %*
set "RESULT=%ERRORLEVEL%"
:done
if not "%RESULT%"=="0" (
    echo.
    echo The llama.cpp manager exited with status %RESULT%.
    echo Copy the error details above before closing this terminal.
    pause
)
exit /b %RESULT%
