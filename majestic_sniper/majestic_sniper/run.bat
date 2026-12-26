@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist config.json copy config.example.json config.json >nul
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -m sniper %*
) else (
  py -3 -m sniper %*
)
pause
