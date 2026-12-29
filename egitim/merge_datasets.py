"""
Birden çok YOLOv8 formatlı veri setini (Roboflow'dan indirilen) tek sette birleştirir.
Sınıf adlarını anahtar kelimeyle eşleştirir, eşleşmeyenleri atar.

Kullanım:
  1) datasets/ klasörünün içine her veri setini ayrı klasör olarak açın:
        datasets/merdiven_seti/ (içinde data.yaml, train/, valid/ ...)
        datasets/cukur_seti/
        datasets/kapi_seti/
  2) python merge_datasets.py
  3) Çıktı: dataset_final/ (+ data.yaml)
"""
import shutil
from pathlib import Path

import yaml

SRC = Path("datasets")
DST = Path("dataset_final")

# Birleşik sınıflar ve her birine eşleşecek anahtar kelimeler (küçük harf)
UNIFIED = {
    "merdiven": ["stair", "step", "merdiven"],
    "cukur": ["pothole", "hole", "lubang", "cukur", "çukur", "manhole"],
    "kapi": ["door", "kapi", "kapı"],
    "kaldirim": ["curb", "kerb", "kaldirim", "kaldırım"],
}
# Hangi sınıflar birleştirilecek? Ortam değişkeni SINIFLAR ile seçilir (virgülle).
# Örn. SINIFLAR="cukur,kapi,kaldirim" -> sınıf numaraları 0,1,2 olur.
import os
_aktif = [x.strip() for x in os.environ.get("SINIFLAR", ",".join(UNIFIED)).split(",") if x.strip()]
UNIFIED = {k: v for k, v in UNIFIED.items() if k in _aktif}
CLASS_LIST = list(UNIFIED)
SPLIT_ALIASES = {"train": "train", "valid": "valid", "val": "valid", "test": "test"}


# Kapı veri setlerinde "door handle" gibi sınıflar "door" kelimesini içerir; bunları kapı sanma
EXCLUDE = ["handle", "knob", "hinge", "lever", "kol"]


def map_name(name: str):
    n = name.lower()
    if any(x in n for x in EXCLUDE):
        return None
    for uid, (uname, kws) in enumerate(UNIFIED.items()):
        if any(k in n for k in kws):
            return uid
    return None


def main():
    if DST.exists():
        shutil.rmtree(DST)
    counts = {c: 0 for c in CLASS_LIST}
    n_img = 0

    for ds in sorted(p for p in SRC.iterdir() if p.is_dir()):
        yml = ds / "data.yaml"
        if not yml.exists():
            print(f"[ATLA] {ds.name}: data.yaml yok")
            continue
        names = yaml.safe_load(yml.read_text(encoding="utf-8"))["names"]
        if isinstance(names, dict):
            names = [names[k] for k in sorted(names)]
        id_map = {i: map_name(n) for i, n in enumerate(names)}
        print(f"[{ds.name}] sınıf eşleşmesi:",
              {names[i]: (CLASS_LIST[u] if u is not None else "ATILDI") for i, u in id_map.items()})

        for split_dir in ds.iterdir():
            if split_dir.name not in SPLIT_ALIASES or not split_dir.is_dir():
                continue
            split = SPLIT_ALIASES[split_dir.name]
            out_img = DST / split / "images"
            out_lbl = DST / split / "labels"
            out_img.mkdir(parents=True, exist_ok=True)
            out_lbl.mkdir(parents=True, exist_ok=True)

            for lbl in (split_dir / "labels").glob("*.txt"):
                new_lines = []
                for line in lbl.read_text().splitlines():
                    parts = line.split()
                    if len(parts) < 5:
                        continue
                    uid = id_map.get(int(float(parts[0])))
                    if uid is None:
                        continue
                    new_lines.append(" ".join([str(uid)] + parts[1:]))
                    counts[CLASS_LIST[uid]] += 1
                if not new_lines:
                    continue
                img = next((split_dir / "images" / (lbl.stem + e)
                            for e in (".jpg", ".jpeg", ".png")
                            if (split_dir / "images" / (lbl.stem + e)).exists()), None)
                if img is None:
                    continue
                tag = f"{ds.name}_{lbl.stem}"
                shutil.copy(img, out_img / (tag + img.suffix))
                (out_lbl / (tag + ".txt")).write_text("\n".join(new_lines))
                n_img += 1

    # Roboflow bazen valid yerine sadece train verir: yoksa train'den ayır
    if not (DST / "valid" / "images").exists():
        (DST / "valid" / "images").mkdir(parents=True)
        (DST / "valid" / "labels").mkdir(parents=True)
        imgs = sorted((DST / "train" / "images").glob("*"))
        for img in imgs[::10]:  # %10'u doğrulama
            lbl = DST / "train" / "labels" / (img.stem + ".txt")
            shutil.move(str(img), DST / "valid" / "images" / img.name)
            shutil.move(str(lbl), DST / "valid" / "labels" / lbl.name)

    # Sadece etiketi olan sınıfları listede tut (ör. yalnızca merdiven varsa tek sınıf)
    last = max((i for i, c in enumerate(CLASS_LIST) if counts[c] > 0), default=0)
    data = {
        "path": str(DST.resolve()),
        "train": "train/images",
        "val": "valid/images",
        "names": {i: CLASS_LIST[i] for i in range(last + 1)},
    }
    (DST / "data.yaml").write_text(yaml.dump(data, allow_unicode=True), encoding="utf-8")
    print(f"\nToplam görüntü: {n_img}")
    print("Sınıf başına etiket sayısı:", counts)
    print("Bazı sınıfta 300'den az etiket varsa o sınıf için daha fazla veri ekleyin.")


if __name__ == "__main__":
    main()
