@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3.12 -m venv .venv || py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if not exist config.json copy config.example.json config.json >nul
echo Готово. Отредактируйте config.json и запустите run.bat
pause
