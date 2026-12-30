# Görme Asistanı

Görme engelli bireyler için gömülü yapay zekâ destekli, gerçek zamanlı engel uyarı sistemi.
Kullanıcının göğsüne takılan Raspberry Pi 3 ve Camera Module 3, önündeki engelin türünü, yönünü ve yaklaşık uzaklığını bulur ve kulaklıktan Türkçe sesle bildirir ("Dikkat! önünde insan, çok yakın").

Balıkesir Üniversitesi, Bilgisayar Mühendisliği, Gömülü Sistemler dersi final projesi (2026–2027 Güz).
Takım **ALPAYB**: Safa Kaya, Nisanur Cünnük.

**Demo videosu:** https://youtu.be/ZKg4tqx5rsQ

## İki çalışma modu

| | PC (laptop) modu | Gömülü mod |
|---|---|---|
| Yapay zekâ nerede çalışır? | Dizüstü bilgisayarda (YOLO, PyTorch) | Raspberry Pi'nin kendisinde (ONNX Runtime) |
| Pi'nin görevi | Kamera görüntüsünü Wi-Fi ile yayınlar (MJPEG) | Görüntüyü alır, işler, sesli uyarıyı kendisi verir |
| Hız (ölçülen) | 10,8 kare/sn | 1,2 kare/sn |
| Ne zaman? | Yüksek hız gerektiğinde | Laptop olmadan, tek başına taşınabilir kullanım |

Mod, izleme panelindeki düğmeyle ya da MQTT komutuyla (`gorme/cmd/calisma_modu` = `laptop` / `pi`) değiştirilir.

## Gömülü sistem / IoT bileşenleri

- **Sensörler:** kamera, işlemci sıcaklık sensörü, Wi-Fi sinyal gücü (RSSI)
- **Aktüatör / geri bildirim:** kartın ACT LED'i (tehlikede hızlı, bağlantı yokken yavaş yanıp söner), kulaklıkta Türkçe ses
- **Haberleşme:** Wi-Fi + MQTT (Pi üzerinde Mosquitto broker'ı), görüntü için HTTP/MJPEG
- **Zamanlayıcı ve kesme:** 1 sn'lik zamanlayıcıyla telemetri yayını; SIGTERM/SIGINT sinyal kesmesiyle temiz kapanış; MQTT son vasiyet (LWT) ile "offline" bildirimi
- **İzleme paneli:** Flask web paneli (`panel.py`): canlı değerler, 5 dakikalık grafikler, kameranın gördüğü kare, komut düğmeleri

### MQTT konuları

| Konu | Yön | İçerik |
|---|---|---|
| `gorme/pi/telemetri` | Pi → panel | JSON, 1 sn: sıcaklık, RSSI, yayın durumu |
| `gorme/pi/durum`, `gorme/laptop/durum` | cihaz → panel | online / offline (LWT) |
| `gorme/laptop/uyari` | cihaz → panel | son sesli uyarı |
| `gorme/yz/kare` | cihaz → panel | kutuları çizilmiş kamera karesi (JPEG) |
| `gorme/cmd/mod`, `esik`, `led`, `calisma_modu` | panel → cihaz | yalnız tehlike modu, tehlike mesafesi, LED testi, çalışma modu |

## Çalıştırma

1. Telefonda hotspot'u açın (2,4 GHz), laptopu da ona bağlayın.
2. Raspberry Pi'ye güç verin, 2 dakika bekleyin.
3. `pi_ile_baslat.bat` → PC modu ve izleme paneli (http://localhost:5000) açılır.
4. Gömülü moda geçmek için paneldeki **Gömülü mod** düğmesine basın (ya da `pi_modu_baslat.bat`).

Yedek: `laptop_kamera_ile_baslat.bat` laptopun kendi kamerasıyla çalışır.

Kurulum: `iot_kurulum.bat` (MQTT + panel), `pi_yz_kurulum.bat` (gömülü mod), `ses_kurulum.bat` (Türkçe ses dosyaları).

## Dosyalar

| Dosya | Görevi |
|---|---|
| `main.py` | PC modu: görüntü, nesne tespiti, yön ve mesafe, uyarı kararı |
| `iot.py` | PC modunun MQTT istemcisi |
| `panel.py`, `panel.html` | İzleme paneli |
| `tts.py`, `pregenerate.py` | Türkçe ses motoru ve ses dosyalarının önceden üretilmesi |
| `measure.py` | Mesafe doğruluğu ölçümü |
| `pi/pi_main.py` | Gömülü mod: Pi üzerinde ONNX ile tespit ve sesli uyarı |
| `pi/pi_iot.py` | Pi telemetrisi, LED, komutlar (zamanlayıcı + sinyal kesmesi) |
| `pi/pi_kamera_sunucu.py` | PC modu için MJPEG kamera yayını |
| `pi/*.service`, `pi/*.sh`, `pi/mosquitto-gorme.conf` | Pi servisleri ve kurulum betikleri |
| `egitim/` | Merdiven ve çukur/kapı/kaldırım modellerinin eğitimi (Colab) |
| `olcumler/` | Mesafe ölçüm sonuçları |

Model dosyaları (`*.pt`, `*.onnx`) ve ses önbelleği boyutları nedeniyle depoda yoktur.

## Tanınan nesneler

- Genel model (YOLO26n, COCO): insan, köpek, kedi, araba, bisiklet, motosiklet, otobüs, kamyon, sandalye, koltuk, masa, yatak, buzdolabı, televizyon, tuvalet, saksı, trafik ışığı, dur levhası, yangın musluğu, bank
- Kendi eğittiğimiz modeller: merdiven, çukur, kapı, kaldırım

## Mesafe hesabı

Pinhole kamera modeli: d = H · f / h (H gerçek boy, h kutu yüksekliği). Camera Module 3'ün dikey görüş açısı 41°; ölçümde 2 m'de %0, 3 m'de %1,7 hata.
