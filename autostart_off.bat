@echo off
chcp 65001 >nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Gravion.lnk" 2>nul
echo Автозапуск Гравиона выключен.
pause
