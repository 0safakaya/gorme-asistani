"""
Mesafe doğruluk ölçümü + otomatik kalibrasyon önerisi

Kullanım:
  python measure.py chair 0.95     -> sandalye, GERÇEK boyu 0.95 m (şerit metreyle ölçün!)
  python measure.py person 1.75    -> insan, gerçek boyu 1.75 m
  python measure.py chair          -> kodun varsayılan boyu (0.90 m) kullanılır

Nasıl ölçülür:
  1) Nesneyi kameradan 2, 3, 4 m'ye koyun (şerit metre), TAMAMI kadrajda olsun.
  2) Nesne sabitken, pencereye tıklayıp o sayı tuşuna (2, 3, 4) basın.
     Program son 15 karenin ortancasını alır (titreme azalır).
  3) Her mesafeyi 3 kez tekrarlayın. 'q' ile çıkın.
  4) Sonda "ÖNERİLEN VFOV_DEG" yazar. main.py'deki değeri ona değiştirin.
"""
import csv
import math
import os
import statistics
import sys
from collections import deque

import cv2
from ultralytics import YOLO

from main import (CAMERA_SOURCE, CLASSES, CONF_THRESHOLD, MODEL_PATH,
                  VFOV_DEG, estimate_distance, LatestFrame)

target = sys.argv[1] if len(sys.argv) > 1 else "person"
if target not in CLASSES:
    raise SystemExit(f"Desteklenen sınıflar: {', '.join(CLASSES)}")
tr_name, default_h = CLASSES[target]
real_h = float(sys.argv[2]) if len(sys.argv) > 2 else default_h
print(f"Nesne: {tr_name}, kullanılan gerçek boy: {real_h} m, mevcut VFOV_DEG: {VFOV_DEG}")

model = YOLO(MODEL_PATH)
cap = LatestFrame(CAMERA_SOURCE) if isinstance(CAMERA_SOURCE, str) else cv2.VideoCapture(CAMERA_SOURCE)
recent = deque(maxlen=15)   # son karelerin kutu yükseklikleri (piksel)
rows = []                   # (gercek, tahmin, kutu_px)
frame_h = None

while True:
    ok, frame = cap.read()
    if not ok:
        break
    h, w = frame.shape[:2]
    frame_h = h
    res = model(frame, conf=CONF_THRESHOLD, verbose=False)[0]

    best = None
    for b in res.boxes:
        if model.names[int(b.cls[0])] != target:
            continue
        x1, y1, x2, y2 = map(int, b.xyxy[0])
        if best is None or (y2 - y1) > (best[3] - best[1]):
            best = (x1, y1, x2, y2)

    truncated = False
    if best:
        x1, y1, x2, y2 = best
        m = 4
        truncated = y1 <= m or y2 >= h - m or x1 <= m or x2 >= w - m
        recent.append(y2 - y1)
        est_now = estimate_distance(y2 - y1, real_h, h)
        col = (0, 0, 255) if truncated else (0, 200, 0)
        cv2.rectangle(frame, (x1, y1), (x2, y2), col, 2)
        cv2.putText(frame, f"tahmin {est_now:.2f} m" + (" KESIK" if truncated else ""),
                    (x1, max(y1 - 8, 15)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, 2)
    else:
        recent.clear()

    cv2.putText(frame, f"{tr_name} | 2-5 tusu: gercek mesafe | q: cikis | kayit: {len(rows)}",
                (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
    cv2.imshow("Olcum", frame)

    k = cv2.waitKey(1) & 0xFF
    if k == ord("q"):
        break
    if ord("1") <= k <= ord("5"):
        if not best or truncated:
            print("Kaydedilmedi: nesne görünmüyor ya da kadrajdan taşıyor.")
        elif len(recent) < 10:
            print("Kaydedilmedi: biraz bekleyin, nesne sabit görünsün.")
        else:
            true_d = float(chr(k))
            med_h = statistics.median(recent)
            est = estimate_distance(med_h, real_h, h)
            rows.append((true_d, est, med_h))
            print(f"Kaydedildi: gercek {true_d:.1f} m, tahmin {est:.2f} m (kutu {med_h:.0f} px)")

cap.release()
cv2.destroyAllWindows()

if rows:
    os.makedirs("olcumler", exist_ok=True)
    out_path = os.path.join("olcumler", "olcum.csv")
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(["nesne", "gercek_boy_m", "gercek_m", "tahmin_m", "kutu_px", "hata_yuzde"])
        for t, e, px in rows:
            wr.writerow([target, real_h, t, round(e, 2), round(px), round(abs(e - t) / t * 100, 1)])

    print("\nGercek(m)  Ort.Tahmin(m)  Ort.Hata(%)  Olcum")
    for t in sorted({r[0] for r in rows}):
        es = [e for tt, e, _ in rows if tt == t]
        mean = sum(es) / len(es)
        print(f"{t:8.1f}  {mean:13.2f}  {abs(mean - t) / t * 100:11.1f}  {len(es):5d}")

    ratios = [e / t for t, e, _ in rows]
    s = statistics.median(ratios)
    spread = (max(ratios) - min(ratios)) / s * 100
    new_vfov = math.degrees(2 * math.atan(math.tan(math.radians(VFOV_DEG / 2)) * s))
    print(f"\nTahmin/gerçek oranı (ortanca): {s:.2f}  (1.00 = kusursuz)")
    print(f"Ölçümler arası dağılım: %{spread:.0f}")
    print(f"ÖNERİLEN VFOV_DEG = {new_vfov:.1f}   (şu an {VFOV_DEG})")
    if spread > 25:
        print("UYARI: Ölçümler birbirinden çok farklı. Nesne sabit durmuyor ya da kutu "
              "nesnenin farklı yerlerini kapsıyor olabilir. Daha sabit/net bir nesneyle deneyin.")
    print(f"{out_path} kaydedildi.")
