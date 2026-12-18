@echo off
"%~dp0.venv\Scripts\python.exe" "%~dp0floor_web.py"
if errorlevel 1 pause
