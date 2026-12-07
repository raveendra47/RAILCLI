@echo off
setlocal
set "APP_DIR=D:\Codes\Python\Railways"

if exist "%APP_DIR%\.venv\Scripts\python.exe" (
    set "PY=%APP_DIR%\.venv\Scripts\python.exe"
) else if exist "%APP_DIR%\venv\Scripts\python.exe" (
    set "PY=%APP_DIR%\venv\Scripts\python.exe"
) else (
    set "PY=python"
)

pushd "%APP_DIR%"
"%PY%" "%APP_DIR%\main.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
popd
exit /b %EXIT_CODE%