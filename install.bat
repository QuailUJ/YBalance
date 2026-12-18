@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.11 -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt requests || goto :fail
if not defined ZED_SDK_ROOT_DIR set "ZED_SDK_ROOT_DIR=C:\Program Files (x86)\ZED SDK"
if not exist "%ZED_SDK_ROOT_DIR%\get_python_api.py" (
  echo ZED SDK not found. Install the ZED SDK first, then run this file again.
  goto :fail
)
".venv\Scripts\python.exe" "%ZED_SDK_ROOT_DIR%\get_python_api.py" || goto :fail
echo.
echo Done. Run start.bat to open the program.
pause
exit /b 0

:fail
echo.
echo Install failed. See the messages above.
pause
exit /b 1
