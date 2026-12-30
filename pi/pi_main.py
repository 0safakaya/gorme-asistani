"""
Görme asistanı · GÖMÜLÜ MOD: yapay zekâ doğrudan Raspberry Pi 3 üzerinde çalışır (laptop gerekmez).

Akış:  Kamera (picamera2, 320x180, tüm sensör)  ->  ONNX modelleri (onnxruntime, 320x320)
       ->  yön + mesafe  ->  uyarı kararı (tek uyarı)  ->  Pi'nin kulaklık girişinden Türkçe ses (mpg123)
       ->  MQTT ile izleme paneline durum (laptop modundaki konular ve biçim aynı).

Laptop modundaki main.py ile aynı kuralları kullanır; fark:
  - PyTorch/Ultralytics yerine onnxruntime (Pi 3'e sığması için),
  - görüntü 320 piksel (hız için),
  - genel model her karede, kendi modellerimiz sırayla her 3 karede bir.

Servis: gorme-ai.service  (pi_modu_baslat.bat / pi_modu_durdur.bat ile laptoptan açılıp kapanır)
"""
import ast
import hashlib
import json
import math
import os
import signal
import statistics
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import onnxruntime as ort

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None
try:
    import simplejpeg                    # picamera2 ile birlikte kurulu gelir
except ImportError:
    simplejpeg = None

KLASOR = Path(__file__).resolve().parent
MODEL_KLASORU = KLASOR / "modeller"
SES_KLASORU = KLASOR / "ses_onbellek"
SES_ADI, SES_HIZI = "tr-TR-EmelNeural", "+10%"        # laptoptaki tts.py ile aynı (dosya adları aynı olsun)

# ---------------- AYARLAR (main.py ile aynı değerler) ----------------
KARE_G, KARE_Y = 256, 144        # kameradan istenen kare (16:9, tüm sensör; küçültmeyi kameranın ISP'si yapar)
MODEL_BOYUT = 256                # modellerin giriş boyutu (laptopta 640) - Pi 3'te hız ve ısı için küçük
CONF_THRESHOLD = 0.45
CUSTOM_MODELS = [
    ("best.onnx", {"merdiven": dict(ad="merdiven", acil=True, conf=0.50)}),
    ("best_3sinif.onnx", {
        "cukur": dict(ad="çukur", acil=True, conf=0.65, alt_kenar_min=0.50, insanda_gizle=True),
        "kapi": dict(ad="kapı", acil=False, conf=0.60, alt_kenar_min=0.60, boy_en_min=1.4),
        "kaldirim": dict(ad="kaldırım", acil=False, conf=0.50),
    }),
]
CUSTOM_EVERY_N = 6               # kendi modellerimizin her biri 6 karede bir (sırayla: biri 0., diğeri 3. karede)
SICAK_UYARI_C = 75.0             # işlemci bu sıcaklığı geçerse kareler arasına bekleme koyarak Pi'yi dinlendir
SICAK_KRITIK_C = 80.0            # bu sıcaklıkta Pi kendini yavaşlatmaya başlar; daha uzun bekleriz
DEDUPE_IOU = 0.50
CUSTOM_BONUS = 0.10
HIDE_IN_PERSON_RATIO = 0.50
HIDE_IN_PERSON_UPPER = 0.60
CUSTOM_NEAR_BOTTOM = 0.75
CUSTOM_NEAR_HEIGHT = 0.45
VFOV_DEG = 41.0
CONFIRM_FRAMES = 2               # Pi saniyede daha az kare işlediği için 3 yerine 2
SPEAK_GAP_SEC = 0.8
MSG_MAX_AGE_SEC = 1.5
COOLDOWN_SEC = 5.0
REPEAT_SEC = 12.0
DANGER_REPEAT_SEC = 8.0
FORGET_SEC = 3.0
MAX_DISTANCE_M = 6.0
DANGER_DISTANCE_M = 1.5
DANGER_EXIT_M = 1.8
EDGE_MARGIN = 3
SMOOTH_FRAMES = 3
TRACK_TIMEOUT_SEC = 1.5
CLASSES = {
    "person": ("insan", 1.70), "bicycle": ("bisiklet", 1.00), "car": ("araba", 1.50),
    "motorcycle": ("motosiklet", 1.20), "bus": ("otobüs", 3.00), "truck": ("kamyon", 3.00),
    "traffic light": ("trafik ışığı", 0.80), "stop sign": ("dur levhası", 0.75), "bench": ("bank", 0.85),
    "chair": ("sandalye", 0.73), "couch": ("koltuk", 0.90), "potted plant": ("saksı", 0.60),
    "dining table": ("masa", 0.75), "bed": ("yatak", 0.60), "dog": ("köpek", 0.55), "cat": ("kedi", 0.30),
    "fire hydrant": ("yangın musluğu", 0.70), "toilet": ("tuvalet", 0.70), "tv": ("televizyon", 0.55),
    "refrigerator": ("buzdolabı", 1.70),
}
REAL_WIDTHS = {"person": 0.50}
KARE_GONDER_SN = 2.0             # panele "Pi'nin gördüğü" küçük resmi bu aralıkla gönder


def kutu_ciz(rgb, dets):
    """Kutuları resmin üstüne çizer (OpenCV olmadan, doğrudan piksellerle). Tehlike kırmızı, diğerleri yeşil."""
    img = rgb.copy()
    h, w = img.shape[:2]
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        x1, x2 = max(0, min(x1, w - 1)), max(0, min(x2, w - 1))
        y1, y2 = max(0, min(y1, h - 1)), max(0, min(y2, h - 1))
        renk = (230, 40, 40) if d["danger"] else (40, 200, 70)
        for k in range(2):                                # 2 piksel kalınlık
            img[min(y1 + k, h - 1), x1:x2 + 1] = renk
            img[max(y2 - k, 0), x1:x2 + 1] = renk
            img[y1:y2 + 1, min(x1 + k, w - 1)] = renk
            img[y1:y2 + 1, max(x2 - k, 0)] = renk
    return img


# ---------------- Ses ----------------
def ses_dosyasi(metin):
    anahtar = f"{SES_ADI}|{SES_HIZI}|{metin}".encode("utf-8")
    return SES_KLASORU / (hashlib.md5(anahtar).hexdigest() + ".mp3")


class Speaker:
    """Tek uyarı kuralı: sıra yok, yeni uyarı bekleyenin yerine geçer; bayat uyarı söylenmez.
    Sesler önceden üretilmiş mp3 dosyalarıdır, mpg123 ile Pi'nin kulaklık girişinden çalınır."""

    def __init__(self):
        self.cv = threading.Condition()
        self.pending = None
        self.playing = None
        self.proc = None
        self.quiet_until = 0.0
        threading.Thread(target=self._worker, daemon=True).start()

    def busy(self):
        with self.cv:
            return self.playing is not None or self.pending is not None or time.time() < self.quiet_until

    def say(self, text, urgent=False):
        with self.cv:
            if self.pending and self.pending[2] and not urgent:
                return
            self.pending = (text, time.time(), urgent)
            if urgent and self.playing and not self.playing[1] and self.proc:
                self.proc.terminate()
            self.cv.notify()

    def _worker(self):
        while True:
            with self.cv:
                while self.pending is None:
                    self.cv.wait()
                text, t, urgent = self.pending
                self.pending = None
                if time.time() - t > MSG_MAX_AGE_SEC:
                    continue
                self.playing = (text, urgent)
            print("[SES]", text, flush=True)
            dosya = ses_dosyasi(text)
            if dosya.exists():
                try:
                    self.proc = subprocess.Popen(["mpg123", "-q", str(dosya)],
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.proc.wait()
                except OSError as e:
                    print("[UYARI] Ses çalınamadı:", e)
            else:
                print("[UYARI] Ses dosyası yok:", text)
            with self.cv:
                self.playing, self.proc = None, None
                self.quiet_until = time.time() + SPEAK_GAP_SEC


# ---------------- Model ----------------
class OnnxModel:
    """Ultralytics'ten NMS dahil dışa aktarılmış YOLO modeli: çıkış (1, 100, 6) = x1 y1 x2 y2 güven sınıf."""

    def __init__(self, yol):
        secenek = ort.SessionOptions()
        secenek.intra_op_num_threads = 4                  # Pi 3'ün 4 çekirdeği
        self.sess = ort.InferenceSession(str(yol), secenek, providers=["CPUExecutionProvider"])
        self.giris = self.sess.get_inputs()[0].name
        meta = self.sess.get_modelmeta().custom_metadata_map
        self.names = {int(k): v for k, v in ast.literal_eval(meta["names"]).items()}   # ör. {0: 'person', ...}

    def __call__(self, x, pad, conf):
        cikis = self.sess.run(None, {self.giris: x})[0][0]
        sonuc = []
        for x1, y1, x2, y2, c, k in cikis:
            if c < conf:
                continue
            sonuc.append((self.names[int(k)], float(c),
                          (int(x1), int(max(y1 - pad, 0)), int(x2), int(min(y2 - pad, KARE_Y)))))
        return sonuc


def hazirla(rgb):
    """320x180 kareyi üstten-alttan gri dolgu ile 320x320'ye tamamlar (Ultralytics 'letterbox' ile aynı)."""
    h, w = rgb.shape[:2]
    pad = (MODEL_BOYUT - h) // 2
    tampon = np.full((MODEL_BOYUT, MODEL_BOYUT, 3), 114, np.uint8)
    tampon[pad:pad + h, :w] = rgb
    return (tampon.transpose(2, 0, 1)[None].astype(np.float32) / 255.0), pad


# ---------------- Yardımcılar (main.py ile aynı) ----------------
def cpu_sicaklik():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read()) / 1000
    except (OSError, ValueError):
        return 0.0


def focal(h):
    return h / (2 * math.tan(math.radians(VFOV_DEG / 2)))


def iou(a, b):
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(1, union)


def inside_ratio(box, other):
    ix1, iy1, ix2, iy2 = max(box[0], other[0]), max(box[1], other[1]), min(box[2], other[2]), min(box[3], other[3])
    return max(0, ix2 - ix1) * max(0, iy2 - iy1) / max(1, (box[2] - box[0]) * (box[3] - box[1]))


def in_person_upper(box, person):
    cy = (box[1] + box[3]) / 2
    return inside_ratio(box, person) >= HIDE_IN_PERSON_RATIO and cy < person[1] + HIDE_IN_PERSON_UPPER * (person[3] - person[1])


def dedupe(dets):
    kept = []
    for d in sorted(dets, key=lambda x: x["conf"], reverse=True):
        if not any(d["name"] != k["name"] and iou(d["box"], k["box"]) >= DEDUPE_IOU for k in kept):
            kept.append(d)
    return kept


def metre_text(dist, esik):
    return "çok yakın" if dist < esik else f"{min(max(int(dist + 0.5), 2), 6)} metre"


def direction(cx, w):
    return "solunda" if cx < w / 3 else ("sağında" if cx > 2 * w / 3 else "önünde")


class DistanceSmoother:
    def __init__(self):
        self.tracks = []

    def update(self, name, box, dist, now, w):
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        best, best_score = None, 0.0
        for t in self.tracks:
            if t["name"] != name:
                continue
            tx, ty = (t["box"][0] + t["box"][2]) / 2, (t["box"][1] + t["box"][3]) / 2
            score = max(iou(box, t["box"]), 1.0 - math.hypot(cx - tx, cy - ty) / (0.3 * w))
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


# ---------------- MQTT (laptop modundaki konuların aynısı; panel değişmeden çalışır) ----------------
class IoT:
    def __init__(self, ayarlar):
        self.ayarlar, self.durum, self.lock, self.bagli, self.c = ayarlar, {}, threading.Lock(), False, None
        self.durdu = False
        if mqtt is None:
            return
        try:
            self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="gorme-pi-yz")
        except AttributeError:
            self.c = mqtt.Client(client_id="gorme-pi-yz")
        self.c.will_set("gorme/laptop/durum", "offline", qos=1, retain=True)
        self.c.on_connect = self._baglandi
        self.c.on_disconnect = lambda *a: setattr(self, "bagli", False)
        self.c.on_message = self._mesaj
        self.c.connect_async("localhost", 1883, keepalive=10)
        self.c.loop_start()
        self._zamanla()

    def _baglandi(self, c, *a):
        self.bagli = True
        c.publish("gorme/laptop/durum", "online", qos=1, retain=True)
        c.publish("gorme/laptop/kamera", "bagli", qos=1, retain=True)
        c.subscribe([("gorme/cmd/mod", 1), ("gorme/cmd/esik", 1)])
        self._ayarlar()

    def _mesaj(self, c, u, msg):
        v = msg.payload.decode("utf-8", "ignore").strip()
        if msg.topic == "gorme/cmd/mod" and v in ("normal", "sadece_tehlike"):
            self.ayarlar["mod"] = v
        elif msg.topic == "gorme/cmd/esik":
            try:
                self.ayarlar["esik"] = min((1.5, 2.0, 2.5), key=lambda e: abs(e - float(v.replace(",", "."))))
            except ValueError:
                return
        self._ayarlar()

    def _ayarlar(self):
        if self.bagli:
            self.c.publish("gorme/laptop/ayarlar", json.dumps(self.ayarlar), qos=1, retain=True)

    def _zamanla(self):
        if not self.durdu:
            t = threading.Timer(1.0, self._periyodik)       # zamanlayıcı: 1 sn'de bir durum
            t.daemon = True
            t.start()

    def _periyodik(self):
        try:
            if self.bagli:
                with self.lock:
                    v = dict(self.durum)
                v.update(self.ayarlar, zaman=round(time.time(), 2), cihaz="Raspberry Pi 3")
                self.c.publish("gorme/laptop/durum_verisi", json.dumps(v, ensure_ascii=False))
        finally:
            self._zamanla()

    def durum_guncelle(self, **kw):
        with self.lock:
            self.durum.update(kw)

    def uyari(self, metin, tehlike):
        if self.bagli:
            self.c.publish("gorme/laptop/uyari", json.dumps(
                {"zaman": round(time.time(), 2), "metin": metin, "tehlike": bool(tehlike)}, ensure_ascii=False), qos=1)

    def kare(self, jpeg):
        if self.bagli:
            self.c.publish("gorme/yz/kare", jpeg, qos=0)

    def kapat(self):
        self.durdu = True
        if self.c:
            try:
                self.c.publish("gorme/laptop/durum", "offline", qos=1, retain=True).wait_for_publish(1)
            except Exception:
                pass
            self.c.loop_stop()


# ---------------- Ana döngü ----------------
durdur = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: durdur.set())      # kesme: servis durdurulunca temiz kapanış
signal.signal(signal.SIGINT, lambda *a: durdur.set())


def main():
    from picamera2 import Picamera2
    from libcamera import controls

    genel = OnnxModel(MODEL_KLASORU / "yolo26n.onnx")
    ozel = []
    for dosya, harita in CUSTOM_MODELS:
        yol = MODEL_KLASORU / dosya
        if yol.exists():
            ozel.append({"model": OnnxModel(yol), "map": harita, "cache": [],
                         "conf": min(c["conf"] for c in harita.values())})
            print("[BİLGİ] Özel model yüklendi:", dosya, flush=True)

    kamera = Picamera2()
    kamera.configure(kamera.create_video_configuration(
        main={"size": (KARE_G, KARE_Y), "format": "BGR888"},     # BGR888 = bellekte R,G,B sırası
        raw={"size": (2304, 1296)}, buffer_count=2, controls={"FrameRate": 10}))
    kamera.start()
    try:
        kamera.set_controls({"AfMode": controls.AfModeEnum.Continuous})
    except Exception:
        pass

    speaker = Speaker()
    ayarlar = {"mod": "normal", "esik": DANGER_DISTANCE_M}
    iot = IoT(ayarlar)
    smoother = DistanceSmoother()
    last_spoken, streak, in_danger = {}, {}, set()
    fps, son, kare_no = 0.0, time.time(), 0
    son_kare_gonderim = 0.0
    sicaklik = cpu_sicaklik()
    speaker.say("Sistem hazır")
    print("Gömülü mod çalışıyor.", flush=True)

    while not durdur.is_set():
        rgb = kamera.capture_array("main")[:KARE_Y, :KARE_G, :3]
        t0 = time.time()
        h, w = rgb.shape[:2]
        kare_no += 1
        esik = ayarlar["esik"]
        esik_cikis = esik + (DANGER_EXIT_M - DANGER_DISTANCE_M)
        x, pad = hazirla(rgb)
        smoother.cleanup(t0)
        dets, insanlar = [], []

        for ad_en, conf, (x1, y1, x2, y2) in genel(x, pad, CONF_THRESHOLD):
            if ad_en == "person":
                insanlar.append((x1, y1, x2, y2))
            if ad_en not in CLASSES:
                continue
            tr, gercek_h = CLASSES[ad_en]
            kesik_d = y1 <= EDGE_MARGIN or y2 >= h - EDGE_MARGIN
            kesik_y = x1 <= EDGE_MARGIN or x2 >= w - EDGE_MARGIN
            buyuk = (y2 - y1) > 0.5 * h or (x2 - x1) > 0.5 * w
            known = True
            if not kesik_d:
                dist = gercek_h * focal(h) / max(y2 - y1, 1)
            elif not kesik_y and ad_en in REAL_WIDTHS:
                dist = REAL_WIDTHS[ad_en] * focal(h) / max(x2 - x1, 1)
            else:
                dist = gercek_h * focal(h) / max(y2 - y1, 1)
                if buyuk:
                    dist = min(dist, 0.8)
                elif dist >= esik:
                    known = False
            if known:
                dist = smoother.update(tr, (x1, y1, x2, y2), dist, t0, w)
                if dist > MAX_DISTANCE_M:
                    continue
            yon = direction((x1 + x2) / 2, w)
            tehlike = known and dist < (esik_cikis if tr in in_danger else esik)
            if known:
                seviye = "çok yakın" if tehlike else metre_text(dist, esik)
                soz = f"Dikkat! {yon} {tr}, {seviye}" if tehlike else f"{yon} {tr}, {seviye}"
                etiket = f"{tr}, {seviye}"
            else:
                seviye, soz, etiket = None, f"{yon} {tr}", f"{tr} (mesafe ?)"
            dets.append(dict(dist=dist, name=tr, side=yon, box=(x1, y1, x2, y2), danger=tehlike, say=soz,
                             label=etiket, level=seviye, conf=conf, metre=known))

        for i, cm in enumerate(ozel):
            if kare_no % CUSTOM_EVERY_N == i * (CUSTOM_EVERY_N // 2):
                cm["cache"] = []
                for ad, conf, (x1, y1, x2, y2) in cm["model"](x, pad, cm["conf"]):
                    cfg = cm["map"].get(ad)
                    if cfg is None or conf < cfg["conf"] or y2 < cfg.get("alt_kenar_min", 0.0) * h:
                        continue
                    if cfg.get("insanda_gizle") and any(in_person_upper((x1, y1, x2, y2), p) for p in insanlar):
                        continue
                    kesik_dikey = y1 <= EDGE_MARGIN or y2 >= h - EDGE_MARGIN     # kapı: uzun-ince olmalı
                    if not kesik_dikey and (y2 - y1) < cfg.get("boy_en_min", 0.0) * max(x2 - x1, 1):
                        continue
                    yon = direction((x1 + x2) / 2, w)
                    yakin = y2 >= CUSTOM_NEAR_BOTTOM * h or (y2 - y1) >= CUSTOM_NEAR_HEIGHT * h
                    tehlike = yakin and cfg["acil"]
                    soz = (f"Dikkat! {yon} {cfg['ad']}, yakın" if tehlike else
                           f"{yon} {cfg['ad']}, yakın" if yakin else f"{yon} {cfg['ad']}")
                    cm["cache"].append(dict(dist=1.0 if tehlike else (1.6 if yakin else 3.0), name=cfg["ad"],
                                            side=yon, box=(x1, y1, x2, y2), danger=tehlike, say=soz,
                                            label=f"{cfg['ad']}, yakın" if yakin else cfg["ad"],
                                            level="yakın" if yakin else "uzak", conf=conf + CUSTOM_BONUS, metre=False))
            dets.extend(cm["cache"])

        dets = dedupe(dets)
        dets.sort(key=lambda d: d["dist"])
        simdi = time.time()
        islem_ms = (simdi - t0) * 1000
        anlik = 1.0 / max(simdi - son, 1e-3)
        fps = anlik if fps == 0 else 0.8 * fps + 0.2 * anlik
        son = simdi
        metreli = [d["dist"] for d in dets if d["metre"]]
        iot.durum_guncelle(fps=round(fps, 1), islem_ms=round(islem_ms), kamera="bagli",
                           en_yakin_m=round(min(metreli), 2) if metreli else None,
                           nesneler=[{"ad": d["name"], "yon": d["side"], "durum": d["label"], "tehlike": d["danger"],
                                      "mesafe_m": round(d["dist"], 2) if d["metre"] else None} for d in dets[:8]])

        # Uyarı kararı (main.py ile aynı kurallar)
        names_now = {d["name"] for d in dets}
        streak = {n: streak.get(n, 0) + 1 for n in names_now}
        in_danger = {d["name"] for d in dets if d["danger"]}
        for n in [n for n, v in last_spoken.items() if simdi - v["seen"] > FORGET_SEC]:
            del last_spoken[n]
        for n in names_now & last_spoken.keys():
            last_spoken[n]["seen"] = simdi
        for d in sorted(dets, key=lambda x: (not x["danger"], x["dist"])):
            if streak.get(d["name"], 0) < CONFIRM_FRAMES:
                continue
            if ayarlar["mod"] == "sadece_tehlike" and not d["danger"]:
                continue
            prev = last_spoken.get(d["name"])
            if prev is None:
                ok = True
            else:
                g = simdi - prev["t"]
                if d["danger"] and not prev["danger"]:
                    ok = True
                elif d["danger"]:
                    ok = g >= DANGER_REPEAT_SEC
                elif (d["side"], d["level"]) != (prev["side"], prev["level"]):
                    ok = g >= COOLDOWN_SEC
                else:
                    ok = g >= REPEAT_SEC
            if not ok:
                continue
            yeni_tehlike = d["danger"] and not (prev and prev["danger"])
            if speaker.busy() and not yeni_tehlike:
                break
            speaker.say(d["say"], urgent=yeni_tehlike)
            iot.uyari(d["say"], d["danger"])
            last_spoken[d["name"]] = dict(t=simdi, seen=simdi, side=d["side"], level=d["level"], danger=d["danger"])
            break

        if simplejpeg and simdi - son_kare_gonderim >= KARE_GONDER_SN:
            son_kare_gonderim = simdi
            try:
                iot.kare(simplejpeg.encode_jpeg(np.ascontiguousarray(kutu_ciz(rgb, dets)), quality=70,
                                                colorspace="RGB"))
            except Exception as e:
                print("[UYARI] Kare gönderilemedi:", e)

        # Isı koruması: Pi çok ısınırsa kareler arasında dinlendir (hız biraz düşer, Pi yavaşlamaya zorlanmaz)
        if kare_no % 10 == 0:
            sicaklik = cpu_sicaklik()
        if sicaklik >= SICAK_KRITIK_C:
            time.sleep(1.0)
        elif sicaklik >= SICAK_UYARI_C:
            time.sleep(0.4)

        if kare_no % 20 == 0:
            print(f"{fps:.1f} kare/sn, {islem_ms:.0f} ms/kare", flush=True)

    iot.kapat()
    kamera.stop()
    print("Durduruldu.", flush=True)


if __name__ == "__main__":
    main()
