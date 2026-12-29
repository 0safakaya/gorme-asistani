"""
Özel model eğitimi (Google Colab'da GPU ile çalıştırın).
Girdi : dataset_final/ (merge_datasets.py çıktısı)
Çıktı : runs/detect/gorme/weights/best.pt  (+ NCNN sürümü)
Konsolda precision / recall / mAP yazar (rapora koyun).
"""
from pathlib import Path

import yaml
from ultralytics import YOLO

DATA = Path("dataset_final")
cfg = yaml.safe_load((DATA / "data.yaml").read_text(encoding="utf-8"))
cfg["path"] = str(DATA.resolve())      # Windows yolunu bu makineninkiyle değiştir
cfg["train"] = "train/images"
cfg["val"] = "valid/images"
test_dir = DATA / "test" / "images"
has_test = test_dir.exists() and any(test_dir.iterdir())
if has_test:
    cfg["test"] = "test/images"
yaml_path = DATA / "data_train.yaml"
yaml_path.write_text(yaml.dump(cfg, allow_unicode=True), encoding="utf-8")

for split in ("train", "valid", "test"):
    d = DATA / split / "images"
    n = len(list(d.glob("*"))) if d.exists() else 0
    print(f"{split:6s}: {n} görüntü")
print("Sınıflar:", cfg["names"])

model = YOLO("yolo26n.pt")   # küçük ve CPU'da hızlı model: Raspberry Pi için uygun
model.train(
    data=str(yaml_path),
    epochs=40,
    imgsz=640,
    batch=16,
    patience=10,          # 10 epoch iyileşme yoksa erken durdur
    name="gorme",
    hsv_v=0.4, degrees=5, translate=0.1, scale=0.4, fliplr=0.5, mosaic=1.0,
)

best_path = Path(model.trainer.save_dir) / "weights" / "best.pt"
best = YOLO(str(best_path))


def report(title, split):
    m = best.val(data=str(yaml_path), split=split, verbose=False)
    print(f"\n=== {title} ===")
    print(f"Precision : {m.box.mp:.3f}")
    print(f"Recall    : {m.box.mr:.3f}")
    print(f"mAP@50    : {m.box.map50:.3f}")
    print(f"mAP@50-95 : {m.box.map:.3f}")
    for k, ci in enumerate(m.box.ap_class_index):
        print(f"  {best.names[int(ci)]:10s} mAP@50 = {m.box.ap50[k]:.3f}")


report("DOĞRULAMA SETİ (valid)", "val")
if has_test:
    report("TEST SETİ (eğitimde hiç kullanılmadı)", "test")

try:
    best.export(format="ncnn")   # Raspberry Pi için
except Exception as e:
    print("NCNN dışa aktarma atlandı (best.pt yine de kullanılabilir):", e)

print("\nBitti. best.pt konumu:", best_path)
