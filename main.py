"""
Görme Engelliler İçin Gerçek Zamanlı Engel Uyarı Sistemi (v3: merdiven, çukur, kapı, kaldırım)
Kamera -> YOLO26n (20 nesne) + özel modeller (merdiven | çukur, kapı, kaldırım) -> yön + mesafe -> Türkçe sesli uyarı

Çalıştırma:  python main.py   (Pi kamerası için KAMERA ortam değişkeni, bkz. pi_ile_baslat.bat)
Çıkış:       pencerede 'q' tuşu
IoT:         durum MQTT ile yayınlanır (iot.py), izleme paneli: panel.py
Gerekli dosyalar: yolo26n.pt (otomatik iner), best.pt (merdiven modeli), best_3sinif.pt (çukur, kapı, kaldırım modeli)
"""
import math
import os
import statistics
from collections import deque
import threading
import time

import cv2
import numpy as np
from ultralytics import YOLO

from tts import VoiceEngine
from iot import IoT
try:
    from derinlik import DerinlikAlgilayici, koridor_kutusu
except ImportError:            # derinlik.py yoksa sistem derinliksiz çalışır
    DerinlikAlgilayici = None

# ---------------- CONFIG ----------------
CAMERA_INDEX = 0
# Kamera kaynağı: KAMERA ortam değişkeni verilirse o kullanılır. Örn. Pi'den akış:
#   $env:KAMERA="http://gorme.local:8000/stream.mjpg"
_kamera = os.environ.get("KAMERA", str(CAMERA_INDEX)).strip()
CAMERA_SOURCE = int(_kamera) if _kamera.isdigit() else _kamera
MODEL_PATH = "yolo26n.pt"          # genel model (ilk çalıştırmada otomatik iner)
CONF_THRESHOLD = 0.45
# Kendi eğittiğimiz modeller: (dosya, {modeldeki sınıf adı: sınıf ayarları})
#   ad: Türkçe ad | acil: "Dikkat!" ile mi uyarılsın | conf: en düşük güven eşiği
#   alt_kenar_min: kutunun alt kenarı kare yüksekliğinin en az bu oranında olmalı (yere ait nesneler için)
#   insanda_gizle: kutunun çoğu bir insan kutusunun içindeyse yanlış alarm sayıp at
#   boy_en_min: kutu en az bu kadar uzun-ince olmalı (boy/en); kapı dikdörtgendir, pencere/tablo/pano genelde değildir.
#               Kutu üstten ya da alttan kesikse boyu eksik görünür, o zaman bu kontrol yapılmaz.
CUSTOM_MODELS = [
    ("best.pt", {
        "merdiven": dict(ad="merdiven", acil=True, conf=0.50),
    }),
    ("best_3sinif.pt", {
        "cukur": dict(ad="çukur", acil=True, conf=0.65, alt_kenar_min=0.50, insanda_gizle=True),
        "kapi": dict(ad="kapı", acil=False, conf=0.60, alt_kenar_min=0.60, boy_en_min=1.4),
        "kaldirim": dict(ad="kaldırım", acil=False, conf=0.50),
    }),
]
DEDUPE_IOU = 0.50               # farklı etiketli iki kutu bu kadar örtüşüyorsa aynı nesne sayılır, güveni yüksek olan kalır
CUSTOM_BONUS = 0.10             # özel modellerin güvenine bonus (kapı, çukur, merdiven, kaldırım için uzman oldukları için)
HIDE_IN_PERSON_RATIO = 0.50     # kutunun bu oranı insan kutusunun içindeyse at
HIDE_IN_PERSON_UPPER = 0.60     # ... ve kutu merkezi insanın üst %60'ında ise (ayak hizasındaki çukuru koru)
CUSTOM_EVERY_N = 2              # özel modeller sırayla, her 2 karede bir çalışır (hız için)
CUSTOM_NEAR_BOTTOM = 0.75       # kutunun alt kenarı ekranın bu oranından aşağıdaysa "yakın"
CUSTOM_NEAR_HEIGHT = 0.45       # kutu yüksekliği kare yüksekliğinin bu oranından büyükse "yakın"
VFOV_DEG = 41.0                 # Pi Camera Module 3 dikey görüş açısı (üretici: ~41°, tüm sensör modu)
# --- Ses ayarları (uyarıların üst üste binmemesi için) ---
CONFIRM_FRAMES = 3              # nesne en az bu kadar ardışık karede görünmeden konuşmayız (titreyen yanlış alarmlar susar)
SPEAK_GAP_SEC = 0.8             # iki uyarı arasında en az bu kadar sessizlik
MSG_MAX_AGE_SEC = 1.0           # sırada bu süreden uzun bekleyen uyarı bayatlamıştır, söylenmez
COOLDOWN_SEC = 5.0              # aynı nesnenin yönü/mesafesi değişince bile en erken bu kadar sonra tekrar
REPEAT_SEC = 12.0               # hiçbir şey değişmezse aynı nesne bu kadar sonra hatırlatılır
DANGER_REPEAT_SEC = 8.0         # tehlikedeki nesne için "Dikkat!" en sık bu aralıkla tekrarlanır
FORGET_SEC = 3.0                # bu süre görünmeyen nesne unutulur, tekrar gelirse yeniden söylenir
MAX_DISTANCE_M = 6.0
DANGER_DISTANCE_M = 1.5         # bu mesafenin altına girince tehlike başlar...
DANGER_EXIT_M = 1.8             # ...ve bu mesafeyi geçmeden bitmez (sınırda açılıp kapanmayı önler)
KAMERA_KAYIP_SN = 2.0           # akıştan bu kadar süre kare gelmezse "kamera bağlantısı kesildi" denir
SHOW_WINDOW = True
FULLSCREEN = False             # True yaparsan tam ekran başlar; çalışırken 'f' tuşu aç/kapat
WINDOW_NAME = "Gorme Asistani"
SPEAK = True
DERINLIK_YUKLE = True           # derinlik modeli arka planda yüklensin mi (yüklü olursa panelden açılabilir)
DERINLIK_VARSAYILAN = "kapali"  # açılışta derinlik uyarısı kapalı; panelden "Açık" ile açılır
DERINLIK_CUMLE = "Dikkat! önünde engel, çok yakın"

CLASSES = {
    "person": ("insan", 1.70),
    "bicycle": ("bisiklet", 1.00),
    "car": ("araba", 1.50),
    "motorcycle": ("motosiklet", 1.20),
    "bus": ("otobüs", 3.00),
    "truck": ("kamyon", 3.00),
    "traffic light": ("trafik ışığı", 0.80),
    "stop sign": ("dur levhası", 0.75),
    "bench": ("bank", 0.85),
    "chair": ("sandalye", 0.73),
    "couch": ("koltuk", 0.90),
    "potted plant": ("saksı", 0.60),
    "dining table": ("masa", 0.75),
    "bed": ("yatak", 0.60),
    "dog": ("köpek", 0.55),
    "cat": ("kedi", 0.30),
    "fire hydrant": ("yangın musluğu", 0.70),
    "toilet": ("tuvalet", 0.70),
    "tv": ("televizyon", 0.55),
    "refrigerator": ("buzdolabı", 1.70),
}
# Kutu üstten/alttan kesikse genişlikten mesafe hesabı için gerçek genişlikler (metre).
# İnsan için omuz-kol genişliği yaklaşık değerdir, kişiye ve duruşa göre değişir.
REAL_WIDTHS = {"person": 0.50}
EDGE_MARGIN = 4                 # kutu kenara bu kadar pikselden yakınsa "kesik" sayılır
SMOOTH_FRAMES = 5               # mesafe, aynı nesnenin son bu kadar ölçümünün ortancasıyla verilir
TRACK_TIMEOUT_SEC = 1.0         # bu süre görünmeyen nesnenin geçmişi silinir
# ----------------------------------------


class Speaker:
    """Konuşmayı ayrı thread'de yapar; ana döngüyü bloklamaz.
    Kuyruk yok: aynı anda yalnızca bir uyarı bekler, yenisi eskisinin yerine geçer.
    Böylece uyarılar birikip gecikmeli (ekrandakiyle uyuşmayan) okunmaz."""

    def __init__(self):
        self.voice = VoiceEngine() if SPEAK else None
        self.cv = threading.Condition()
        self.pending = None            # (metin, zaman, acil)
        self.playing = None            # o an çalan (metin, acil)
        self.quiet_until = 0.0
        threading.Thread(target=self._worker, daemon=True).start()

    def busy(self):
        with self.cv:
            return (self.playing is not None or self.pending is not None
                    or time.time() < self.quiet_until)

    def say(self, text, urgent=False):
        with self.cv:
            # Bekleyen acil uyarının yerine acil olmayan geçemez
            if self.pending and self.pending[2] and not urgent:
                return
            self.pending = (text, time.time(), urgent)
            # Acil uyarı, çalan sıradan uyarıyı keser (acil uyarıyı kesmez)
            if urgent and self.playing and not self.playing[1] and self.voice:
                self.voice.stop()
            self.cv.notify()

    def _worker(self):
        while True:
            with self.cv:
                while self.pending is None:
                    self.cv.wait()
                text, t, urgent = self.pending
                self.pending = None
                if time.time() - t > MSG_MAX_AGE_SEC:
                    continue                    # bayat uyarı: artık ekrandakiyle uyuşmaz
                self.playing = (text, urgent)
            print("[SES]", text)
            if self.voice:
                self.voice.say(text)
            with self.cv:
                self.playing = None
                self.quiet_until = time.time() + SPEAK_GAP_SEC


def ac_akis(src):
    """Ağ akışını, ulaşılamazsa uzun süre takılmayacak şekilde (3 sn zaman aşımı) açar."""
    try:
        return cv2.VideoCapture(src, cv2.CAP_FFMPEG,
                                [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 3000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 3000])
    except Exception:
        return cv2.VideoCapture(src)


class LatestFrame:
    """Ağdan gelen akışta kareler birikip gecikme yaratmasın diye arka planda sürekli
    okur, ana döngüye her zaman en son kareyi verir. Bağlantı koparsa kendisi yeniden bağlanır."""

    def __init__(self, src):
        self.src = src
        self.cap = ac_akis(src)
        self.lock = threading.Lock()
        self.ok, self.frame = self.cap.read()
        self.last_ok = time.time()
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def isOpened(self):
        return self.cap.isOpened()

    def _run(self):
        while self.running:
            try:
                ok, f = self.cap.read()
            except cv2.error:
                ok, f = False, None          # kapanırken ya da bağlantı koparken olabilir
            if not self.running:
                break
            with self.lock:
                self.ok, self.frame = ok, f
            if ok:
                self.last_ok = time.time()
            else:
                time.sleep(0.05)
                # Uzun süre kare gelmiyorsa bağlantı kopmuştur: kapatıp yeniden açmayı dene
                if time.time() - self.last_ok > KAMERA_KAYIP_SN:
                    try:
                        self.cap.release()
                    except cv2.error:
                        pass
                    if not self.running:
                        break
                    self.cap = ac_akis(self.src)
                    if not self.cap.isOpened():
                        time.sleep(1.0)

    def read(self):
        with self.lock:
            return self.ok, (None if self.frame is None else self.frame.copy())

    def release(self):
        self.running = False
        self.thread.join(timeout=2)      # okuma bitmeden bağlantıyı kapatma
        self.cap.release()


def estimate_distance(bbox_h_px, real_h_m, frame_h_px):
    """Pinhole kamera modeli ile yaklaşık mesafe (metre)."""
    focal_px = frame_h_px / (2 * math.tan(math.radians(VFOV_DEG / 2)))
    return (real_h_m * focal_px) / max(bbox_h_px, 1)


def estimate_distance_by_width(bbox_w_px, real_w_m, frame_h_px):
    """Aynı pinhole modeli, kutunun yüksekliği yerine genişliğiyle (kare pikselleri kare kabul edilir)."""
    focal_px = frame_h_px / (2 * math.tan(math.radians(VFOV_DEG / 2)))
    return (real_w_m * focal_px) / max(bbox_w_px, 1)


_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def ascii_tr(text):
    """OpenCV'nin yazı tipi Türkçe harfleri çizemez; ekrandaki etiketlerde ASCII kullanırız."""
    return text.translate(_ASCII)


def inside_ratio(box, other):
    """box'ın alanının ne kadarı other kutusunun içinde (0 ile 1 arası)."""
    ix1, iy1 = max(box[0], other[0]), max(box[1], other[1])
    ix2, iy2 = min(box[2], other[2]), min(box[3], other[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area = max(1, (box[2] - box[0]) * (box[3] - box[1]))
    return inter / area


class DistanceSmoother:
    """Aynı nesneyi kareden kareye eşleştirip mesafesini son birkaç ölçümün ortancasıyla verir.
    Böylece kutudaki küçük titremeler mesafeyi oynatmaz."""

    def __init__(self):
        self.tracks = []

    def update(self, name, box, dist, now, frame_w):
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        best, best_score = None, 0.0
        for t in self.tracks:
            if t["name"] != name:
                continue
            tx, ty = (t["box"][0] + t["box"][2]) / 2, (t["box"][1] + t["box"][3]) / 2
            yakinlik = 1.0 - math.hypot(cx - tx, cy - ty) / (0.3 * frame_w)
            score = max(iou(box, t["box"]), yakinlik)
            if score > best_score:
                best, best_score = t, score
        if best is None or best_score < 0.2:
            best = {"name": name, "dists": deque(maxlen=SMOOTH_FRAMES)}
            self.tracks.append(best)
        best["box"], best["seen"] = box, now
        best["dists"].append(dist)
        return statistics.median(best["dists"])

    def cleanup(self, now):
        self.tracks = [t for t in self.tracks if now - t["seen"] <= TRACK_TIMEOUT_SEC]


def iou(a, b):
    """İki kutunun kesişim / birleşim oranı (0 ile 1 arası)."""
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(1, union)


def dedupe(dets):
    """Aynı yeri kaplayan ama farklı ad taşıyan kutulardan yalnızca en güvenilirini tut
    (ör. aynı kapıya hem 'kapı' hem 'buzdolabı' denmesini önler)."""
    kept = []
    for d in sorted(dets, key=lambda x: x["conf"], reverse=True):
        if any(d["name"] != k["name"] and iou(d["box"], k["box"]) >= DEDUPE_IOU for k in kept):
            continue
        kept.append(d)
    return kept


def in_person_upper(box, person):
    """Kutu, insan kutusunun içinde ve merkezi insanın üst bölgesinde mi (yüz/gövde)?"""
    cy = (box[1] + box[3]) / 2
    limit = person[1] + HIDE_IN_PERSON_UPPER * (person[3] - person[1])
    return inside_ratio(box, person) >= HIDE_IN_PERSON_RATIO and cy < limit


def metre_text(dist, esik=DANGER_DISTANCE_M):
    """Söylenen ve ekrana yazılan mesafe metni (ikisi hep aynı olsun diye tek yerden)."""
    if dist < esik:
        return "çok yakın"
    return f"{min(max(int(dist + 0.5), 2), 6)} metre"   # 2.5 -> 3 (Python'un round'u 2 verirdi)


def direction(cx, frame_w):
    r = cx / frame_w
    if r < 0.33:
        return "solunda"
    if r > 0.66:
        return "sağında"
    return "önünde"


def main():
    model = YOLO(MODEL_PATH)
    custom = []  # her biri: model, sınıf haritası, son sonuçların önbelleği
    for path, cmap in CUSTOM_MODELS:
        if os.path.exists(path):
            custom.append({"model": YOLO(path), "map": cmap, "cache": [],
                           "conf": min(c["conf"] for c in cmap.values())})
            print("[BİLGİ] Özel model yüklendi:", path)
        else:
            print(f"[UYARI] {path} bulunamadı, bu modelin sınıfları kapalı.")

    cap = LatestFrame(CAMERA_SOURCE) if isinstance(CAMERA_SOURCE, str) else cv2.VideoCapture(CAMERA_SOURCE)
    if not cap.isOpened():
        raise SystemExit(f"Kamera açılamadı ({CAMERA_SOURCE}). Webcam numarasını ya da Pi adresini kontrol edin.")
    speaker = Speaker()
    # Panelden (MQTT) değiştirilebilen ayarlar
    ayarlar = {"mod": "normal", "esik": DANGER_DISTANCE_M, "derinlik": DERINLIK_VARSAYILAN}
    iot = IoT(ayarlar)
    iot.kamera(True)            # önceki çalışmadan kalan "kesildi" bilgisini sıfırla
    # Derinlik modeli arka planda yüklenir; hazır olana kadar (ya da yüklenemezse) sistem derinliksiz çalışır
    derinlik = DerinlikAlgilayici() if (DERINLIK_YUKLE and DerinlikAlgilayici) else None
    kamera_kayip = False
    fps = 0.0
    son_kare_zamani = time.time()
    h, w = 432, 768
    son_kare_gonderim = 0.0
    last_spoken = {}    # nesne adı -> en son söylediğimiz durum
    streak = {}         # nesne adı -> kaç ardışık karedir görünüyor
    in_danger = set()   # şu an tehlike bölgesinde olan nesne adları
    smoother = DistanceSmoother()
    frame_idx = 0
    speaker.say("Sistem hazır")

    fullscreen = FULLSCREEN
    if SHOW_WINDOW:
        cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
        if fullscreen:
            cv2.setWindowProperty(WINDOW_NAME, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    cikis_kodu = 0
    while True:
        if ayarlar.get("cikis"):        # panelden gömülü moda geçildi
            cikis_kodu = 3
            break
        ok, frame = cap.read()
        if not ok:
            if not isinstance(CAMERA_SOURCE, str):
                break                              # webcam okunamıyorsa çık
            # Ağ akışı: bağlantı koptuysa bir kez söyle, pencereyi açık tut, yeniden bağlanmayı bekle
            if not kamera_kayip and time.time() - cap.last_ok > KAMERA_KAYIP_SN:
                kamera_kayip = True
                speaker.say("Kamera bağlantısı kesildi", urgent=True)
                iot.kamera(False)
                iot.durum_guncelle(fps=0.0, nesneler=[], en_yakin_m=None, kamera="kesildi")
            if SHOW_WINDOW:
                siyah = np.zeros((h, w, 3), np.uint8)
                cv2.putText(siyah, "Kamera baglantisi bekleniyor...", (20, h // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
                cv2.imshow(WINDOW_NAME, siyah)
                if (cv2.waitKey(30) & 0xFF) == ord("q"):
                    break
            else:
                time.sleep(0.03)
            continue
        if kamera_kayip:
            kamera_kayip = False
            speaker.say("Kamera bağlantısı geri geldi")
            iot.kamera(True)
        h, w = frame.shape[:2]
        t_basla = time.time()
        esik = ayarlar["esik"]                          # panelden değişebilir
        esik_cikis = esik + (DANGER_EXIT_M - DANGER_DISTANCE_M)
        frame_idx += 1
        detections = []  # her biri: dict
        person_boxes = []  # yanlış çukur alarmını elemek için
        now_t = time.time()
        smoother.cleanup(now_t)

        # --- 1) 20 sınıflı genel model ---
        results = model(frame, conf=CONF_THRESHOLD, verbose=False)[0]
        for box in results.boxes:
            name_en = model.names[int(box.cls[0])]
            if name_en == "person":
                person_boxes.append(tuple(map(int, box.xyxy[0])))
            if name_en not in CLASSES:
                continue
            tr_name, real_h = CLASSES[name_en]
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            trunc_v = y1 <= EDGE_MARGIN or y2 >= h - EDGE_MARGIN      # üstten/alttan kesik
            trunc_h = x1 <= EDGE_MARGIN or x2 >= w - EDGE_MARGIN      # yandan kesik
            big = (y2 - y1) > 0.5 * h or (x2 - x1) > 0.5 * w
            # Mesafe seçimi: kesik kutuda o kenarın ölçüsü güvenilmez.
            #  - Boy tam görünüyorsa (yandan kesik olsa bile) boydan hesapla.
            #  - Boy kesik, genişlik tam ve genişlik bilgisi varsa (insan) genişlikten hesapla.
            #  - İkisi de kesikse: kesik kutu nesneyi küçük gösterir, hesap gerçek mesafeden
            #    UZUN çıkar. Yani sonuç bir üst sınırdır: kısa çıkarsa nesne gerçekten yakındır,
            #    uzun çıkarsa gerçek mesafeyi bilmiyoruz demektir, sayı söylemeyiz.
            known = True
            if not trunc_v:
                dist = estimate_distance(y2 - y1, real_h, h)
            elif not trunc_h and name_en in REAL_WIDTHS:
                dist = estimate_distance_by_width(x2 - x1, REAL_WIDTHS[name_en], h)
            else:
                dist = estimate_distance(y2 - y1, real_h, h)
                if big:
                    dist = min(dist, 0.8)       # çok büyük ve kesik: "çok yakın" kabul et
                elif dist >= esik:
                    known = False               # gerçek mesafe bilinmiyor
            if known:
                dist = smoother.update(tr_name, (x1, y1, x2, y2), dist, now_t, w)
            if dist > MAX_DISTANCE_M and known:
                continue
            side = direction((x1 + x2) / 2, w)
            sinir = esik_cikis if tr_name in in_danger else esik
            danger = known and dist < sinir
            if not known:
                d_txt = None
                say = f"{side} {tr_name}"
                label = f"{tr_name} (mesafe ?)"
            else:
                d_txt = "çok yakın" if danger else metre_text(dist, esik)
                say = f"Dikkat! {side} {tr_name}, {d_txt}" if danger else f"{side} {tr_name}, {d_txt}"
                label = f"{tr_name}, {d_txt}"
            detections.append(dict(dist=dist, name=tr_name, side=side, box=(x1, y1, x2, y2),
                                   danger=danger, say=say, label=label, level=d_txt,
                                   conf=float(box.conf[0]), metre=known))

        # --- 2) Kendi eğittiğimiz modeller (merdiven | çukur, kapı, kaldırım) ---
        for i, cm in enumerate(custom):
            if (frame_idx + i) % CUSTOM_EVERY_N == 0:
                cm["cache"] = []
                cres = cm["model"](frame, conf=cm["conf"], verbose=False)[0]
                for box in cres.boxes:
                    cname = cm["model"].names[int(box.cls[0])]
                    cfg = cm["map"].get(cname)
                    if cfg is None or float(box.conf[0]) < cfg["conf"]:
                        continue
                    tr_name, urgent = cfg["ad"], cfg["acil"]
                    x1, y1, x2, y2 = map(int, box.xyxy[0])
                    # Yere ait nesne (çukur) kadrajın üst yarısında olamaz
                    if y2 < cfg.get("alt_kenar_min", 0.0) * h:
                        continue
                    # Kapı yere değer ve boyu eninden uzundur; duvardaki pencere, pano, dolap kapağı elenir
                    kesik_dikey = y1 <= EDGE_MARGIN or y2 >= h - EDGE_MARGIN
                    if not kesik_dikey and (y2 - y1) < cfg.get("boy_en_min", 0.0) * max(x2 - x1, 1):
                        continue
                    # Çukur bir insanın içinde olamaz (ör. yüzü çukur sanma)
                    if cfg.get("insanda_gizle") and any(
                            in_person_upper((x1, y1, x2, y2), pb) for pb in person_boxes):
                        continue
                    side = direction((x1 + x2) / 2, w)
                    # Bu sınıfların gerçek boyu çok değiştiği için metre vermiyoruz,
                    # yalnızca yakın / uzak ayrımı yapıyoruz.
                    near = (y2 >= CUSTOM_NEAR_BOTTOM * h) or ((y2 - y1) >= CUSTOM_NEAR_HEIGHT * h)
                    danger = near and urgent
                    if danger:
                        say = f"Dikkat! {side} {tr_name}, yakın"
                    elif near:
                        say = f"{side} {tr_name}, yakın"
                    else:
                        say = f"{side} {tr_name}"
                    cm["cache"].append(dict(
                        dist=1.0 if danger else (1.6 if near else 3.0),   # sıralama için sanal değer
                        name=tr_name, side=side, box=(x1, y1, x2, y2), danger=danger, say=say,
                        label=f"{tr_name}, yakın" if near else tr_name, level="yakın" if near else "uzak",
                        conf=float(box.conf[0]) + CUSTOM_BONUS, metre=False))
            detections.extend(cm["cache"])

        detections = dedupe(detections)

        # --- 2b) Derinlik: YOLO'nun tanımadığı engel önümüzde mi? ---
        derinlik_kutu = None
        if derinlik is not None and derinlik.hazir and ayarlar.get("derinlik") == "acik":
            derinlik.gonder(frame)
            sinir = esik_cikis if "engel" in in_danger else esik     # tehlikedeki gibi histerezis
            ds = derinlik.sonuc(sinir)
            derinlik_kutu = koridor_kutusu(w, h)
            if ds and ds["engel"]:
                kx1, _, kx2, _ = derinlik_kutu
                # Önümüzdeki yakın şeyi YOLO zaten tanıyıp söylüyorsa ikinci kez "engel" demeyiz
                aciklanmis = any(
                    min(d["box"][2], kx2) - max(d["box"][0], kx1) > 0
                    and (d["danger"] or (d.get("metre") and d["dist"] < sinir + 0.7))
                    for d in detections)
                if not aciklanmis:
                    if ds["kutu"]:            # engelin kendi sınırı (yoksa koridor)
                        bx1, by1, bx2, by2 = ds["kutu"]
                        engel_kutu = (int(bx1 * w), int(by1 * h), int(bx2 * w) - 1, int(by2 * h) - 1)
                    else:
                        engel_kutu = derinlik_kutu
                    detections.append(dict(
                        dist=ds["en_yakin_m"], name="engel", side="önünde", box=engel_kutu, danger=True,
                        say=DERINLIK_CUMLE, label=f"engel, {ds['en_yakin_m']:.1f} m", level="çok yakın",
                        conf=1.0, metre=True))
        detections.sort(key=lambda d: d["dist"])  # en yakın önce

        # Performans ölçümü: bir karenin işlenme süresi ve saniyedeki kare sayısı
        simdi = time.time()
        islem_ms = (simdi - t_basla) * 1000
        anlik_fps = 1.0 / max(simdi - son_kare_zamani, 1e-3)
        fps = anlik_fps if fps == 0 else 0.9 * fps + 0.1 * anlik_fps
        son_kare_zamani = simdi
        metreli = [d["dist"] for d in detections if d.get("metre")]
        iot.durum_guncelle(
            fps=round(fps, 1), islem_ms=round(islem_ms), kamera="bagli",
            en_yakin_m=round(min(metreli), 2) if metreli else None,
            nesneler=[{"ad": d["name"], "yon": d["side"], "durum": d["label"], "tehlike": d["danger"],
                       "mesafe_m": round(d["dist"], 2) if d.get("metre") else None} for d in detections[:8]])

        # --- 3) Uyarı kararı: her seferinde en fazla TEK uyarı ---
        now = time.time()
        names_now = {d["name"] for d in detections}
        streak = {n: streak.get(n, 0) + 1 for n in names_now}       # görünmeyenin sayacı sıfırlanır
        in_danger = {d["name"] for d in detections if d["danger"]}
        for n in [n for n, v in last_spoken.items() if now - v["seen"] > FORGET_SEC]:
            del last_spoken[n]
        for n in names_now & last_spoken.keys():
            last_spoken[n]["seen"] = now

        # Tehlikedekiler önce, sonra en yakın
        for d in sorted(detections, key=lambda x: (not x["danger"], x["dist"])):
            if streak.get(d["name"], 0) < CONFIRM_FRAMES:
                continue                                 # henüz doğrulanmadı
            if ayarlar["mod"] == "sadece_tehlike" and not d["danger"]:
                continue                                 # panelden "yalnız tehlike" modu seçildi
            prev = last_spoken.get(d["name"])
            if prev is None:
                ok_to_say = True                          # yeni nesne
            else:
                gecen = now - prev["t"]
                if d["danger"] and not prev["danger"]:
                    ok_to_say = True                      # tehlikeye yeni girdi
                elif d["danger"]:
                    ok_to_say = gecen >= DANGER_REPEAT_SEC
                elif (d["side"], d["level"]) != (prev["side"], prev["level"]):
                    ok_to_say = gecen >= COOLDOWN_SEC     # yönü ya da mesafesi değişti
                else:
                    ok_to_say = gecen >= REPEAT_SEC
            if not ok_to_say:
                continue
            # Konuşma sürüyorsa yalnızca tehlikeye yeni giren uyarı araya girebilir
            yeni_tehlike = d["danger"] and not (prev and prev["danger"])
            if speaker.busy() and not yeni_tehlike:
                break
            speaker.say(d["say"], urgent=yeni_tehlike)
            iot.uyari(d["say"], d["danger"])
            last_spoken[d["name"]] = dict(t=now, seen=now, side=d["side"],
                                          level=d["level"], danger=d["danger"])
            break

        if SHOW_WINDOW:
            for d in detections:
                x1, y1, x2, y2 = d["box"]
                color = (0, 0, 255) if d["danger"] else (0, 200, 0)
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                cv2.putText(frame, ascii_tr(d["label"]), (x1, max(y1 - 6, 15)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
            bilgi = f"{fps:.1f} kare/sn | {islem_ms:.0f} ms | esik {esik:.1f} m"
            if derinlik_kutu:
                bilgi += f" | derinlik {derinlik.sure_ms:.0f} ms"
            if ayarlar["mod"] == "sadece_tehlike":
                bilgi += " | yalniz tehlike"
            if not iot.bagli:
                bilgi += " | IoT yok"
            cv2.putText(frame, bilgi, (8, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            # Panelde "kameranın gördüğü" kutusu için 2 sn'de bir küçük resim gönder
            if iot.bagli and time.time() - son_kare_gonderim >= 2.0:
                son_kare_gonderim = time.time()
                kucuk = cv2.resize(frame, (480, int(480 * h / w)))
                ok_jpg, jpg = cv2.imencode(".jpg", kucuk, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok_jpg:
                    iot.kare(jpg.tobytes())
            cv2.imshow(WINDOW_NAME, frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("f"):   # tam ekran aç/kapat
                fullscreen = not fullscreen
                cv2.setWindowProperty(
                    WINDOW_NAME, cv2.WND_PROP_FULLSCREEN,
                    cv2.WINDOW_FULLSCREEN if fullscreen else cv2.WINDOW_NORMAL)

    iot.kapat()
    cap.release()
    cv2.destroyAllWindows()
    return cikis_kodu


if __name__ == "__main__":
    raise SystemExit(main())
