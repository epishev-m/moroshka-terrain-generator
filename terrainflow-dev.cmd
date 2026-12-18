@echo off
rem Запуск для разработки: правки кода, шаблонов и статики видны после обновления страницы.
cd /d "%~dp0"
set TERRAINFLOW_DEBUG=1
uv run python manage.py migrate -v 0
if errorlevel 1 (pause & exit /b 1)
start "" /b cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8000/"
uv run python manage.py runserver 127.0.0.1:8000
if errorlevel 1 pause
