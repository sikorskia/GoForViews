@echo off
setlocal
pushd "%~dp0"
".venv\Scripts\python.exe" -X utf8 build_pages.py
set "code=%errorlevel%"
popd
exit /b %code%
