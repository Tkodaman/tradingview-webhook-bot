@echo off
if "%~1"=="" (
    echo Kullanim: vps.bat "<komut>"
    echo Ornek:    vps.bat "pm2 status"
    echo Ornek:    vps.bat "pm2 logs tv-bot --lines 30 --nostream"
    exit /b 1
)

python "%~dp0tools\vps.py" %*
