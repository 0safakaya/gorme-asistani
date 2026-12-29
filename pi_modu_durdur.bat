@echo off
chcp 65001 >nul
echo Gomulu mod durduruluyor, Pi kamera yayinina (laptop modu) donuyor...
ssh kaya@gorme.local "sudo systemctl start gorme-kamera"
echo Tamam. Laptop modu icin pi_ile_baslat.bat kullanilabilir.
timeout /t 4 >nul
