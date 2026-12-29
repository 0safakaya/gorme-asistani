"""
Raspberry Pi 3 üzerinde çalışır: Pi Camera Module 3 görüntüsünü Wi-Fi ile yayınlar.
Laptoptaki main.py bu akışı okuyup yapay zeka analizini orada yapar.

Pi'de kurulum (bir kez):
    sudo apt update
    sudo apt install -y python3-picamera2 --no-install-recommends

Çalıştırma (Pi'de):
    python3 pi_kamera_sunucu.py

Laptoptan test (tarayıcıda açın):
    http://gorme.local:8000/stream.mjpg      (gorme: Pi'ye verdiğiniz bilgisayar adı)

Bu script Pi'de yapay zeka çalıştırmaz, yalnızca görüntüyü gönderir (Pi 3 çok yavaş kalacağı için).
"""
import io
import socketserver
from http import server
from threading import Condition

from picamera2 import Picamera2
from picamera2.encoders import JpegEncoder
from picamera2.outputs import FileOutput

GENISLIK, YUKSEKLIK = 768, 432   # 16:9, sensörün tamamını görür; Pi 3 için ağırlığı düşük tutuyoruz
SENSOR_MODU = (2304, 1296)       # imx708'in tüm sensörü kullanan (kırpmasız) modu -> geniş görüş açısı
KARE_HIZI = 15                   # saniyedeki kare
PORT = 8000


class StreamingOutput(io.BufferedIOBase):
    def __init__(self):
        self.frame = None
        self.condition = Condition()

    def write(self, buf):
        with self.condition:
            self.frame = buf
            self.condition.notify_all()


class StreamingHandler(server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Age", 0)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
            self.end_headers()
            try:
                while True:
                    with output.condition:
                        output.condition.wait()
                        frame = output.frame
                    self.wfile.write(b"--FRAME\r\n")
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", len(frame))
                    self.end_headers()
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
            except Exception:
                print("İzleyen taraf bağlantıyı kapattı:", self.client_address[0])
        else:
            self.send_error(404)
            self.end_headers()

    def log_message(self, *args):  # terminali kirletmesin
        pass


class StreamingServer(socketserver.ThreadingMixIn, server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


picam2 = Picamera2()
picam2.configure(picam2.create_video_configuration(
    main={"size": (GENISLIK, YUKSEKLIK)},
    raw={"size": SENSOR_MODU},
    controls={"FrameRate": KARE_HIZI},
))
# Camera Module 3: sürekli otomatik odak (yürürken görüntü bulanık kalmasın)
try:
    picam2.set_controls({"AfMode": 2})
except Exception as e:
    print("Otomatik odak ayarlanamadı:", e)

output = StreamingOutput()
picam2.start_recording(JpegEncoder(), FileOutput(output))
print(f"Yayın başladı: http://<pi-adresi>:{PORT}/stream.mjpg  (durdurmak için Ctrl+C)")
try:
    StreamingServer(("", PORT), StreamingHandler).serve_forever()
except KeyboardInterrupt:
    print("\nYayın durduruldu.")
finally:
    picam2.stop_recording()
