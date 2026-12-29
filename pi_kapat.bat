@echo off
chcp 65001 >nul
echo Pi kapatiliyor...
ssh -o ConnectTimeout=8 kaya@gorme.local "sudo shutdown now"
echo Komut gonderildi. Yesil isik sonunce (yaklasik 20 sn) powerbank kablosunu cikarabilirsin.
if not "%~1"=="nopause" pause
if "%~1"=="nopause" timeout /t 5 >nul
