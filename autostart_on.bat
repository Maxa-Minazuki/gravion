@echo off
chcp 65001 >nul
powershell -NoProfile -Command "$py=(Get-Command pythonw).Source; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Gravion.lnk'); $s.TargetPath=$py; $s.Arguments='\"%~dp0launch.pyw\"'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0assets\gravion.ico,0'; $s.Save()"
echo Гравион будет запускаться вместе с Windows.
pause
