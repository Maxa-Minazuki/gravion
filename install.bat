@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Устанавливаю библиотеки для Гравиона...
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env >nul
echo.
echo Готово! Теперь запускайте start.bat
pause
