@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo GOMULU MOD: yapay zeka Raspberry Pi uzerinde calisacak.
echo Ses Pi'nin kulaklik girisinden gelir.
ssh kaya@gorme.local "sudo systemctl start gorme-ai"
if errorlevel 1 (
  echo Pi'ye ulasilamadi. Hotspot'u ve Pi'yi kontrol et.
  pause
  goto :eof
)
set MQTT_HOST=gorme.local
powershell -NoProfile -Command "try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('localhost',5000); exit 0 } catch { exit 1 }"
if errorlevel 1 (
  start "Izleme Paneli" /min venv\Scripts\python.exe panel.py
  timeout /t 3 >nul
)
start "" http://localhost:5000
echo.
echo Gomulu mod basladi. Modeller Pi'de yuklenirken 20-40 saniye bekleyin.
echo Laptop moduna donmek icin: pi_modu_durdur.bat
pause
