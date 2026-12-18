@echo off
cd /d "%~dp0"
uv run python -m terrainflow.launch
if errorlevel 1 pause
