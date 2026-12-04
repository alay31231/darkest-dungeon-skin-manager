@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
pushd "%~dp0" || exit /b 1
if exist "%~dp0地牢工坊.exe" (
  echo Opening the browser fallback. Use the Exit button to stop the local service.
  start "" /wait "%~dp0地牢工坊.exe" --browser %*
  goto finished
)
py -3 -c "import sys;sys.exit(sys.version_info < (3,12))" >nul 2>&1
if not errorlevel 1 (
  py -3 -B -m skin_manager.web_gui %*
  goto finished
)
python -c "import sys;sys.exit(sys.version_info < (3,12))" >nul 2>&1
if not errorlevel 1 (
  python -B -m skin_manager.web_gui %*
  goto finished
)
echo Please install Python 3.12 or newer from python.org with Tcl/Tk and the Python launcher.
popd
pause
exit /b 1
:finished
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
