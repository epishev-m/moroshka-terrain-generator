@echo off
"%~dp0.venv\Scripts\python.exe" "%~dp0flow.py" %*
exit /b %errorlevel%
