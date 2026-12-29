#!/bin/bash
# Gömülü mod kurulumu (Pi'de bir kez çalıştırılır).
set -e
echo "== Paketler =="
sudo apt-get install -y python3-numpy python3-venv mpg123
echo "== Python ortamı ve onnxruntime =="
[ -d ~/yz_venv ] || python3 -m venv --system-site-packages ~/yz_venv
~/yz_venv/bin/pip install --upgrade onnxruntime
echo "== Ses çıkışı: kulaklık girişi =="
printf 'defaults.pcm.card Headphones\ndefaults.ctl.card Headphones\n' | sudo tee /etc/asound.conf >/dev/null
amixer -c Headphones sset PCM 90% >/dev/null 2>&1 || true
echo "== Servis ve izinler =="
sudo cp ~/yz/gorme-ai.service /etc/systemd/system/gorme-ai.service
echo 'kaya ALL=(root) NOPASSWD: /usr/bin/systemctl start gorme-ai, /usr/bin/systemctl start gorme-kamera, /usr/bin/systemctl stop gorme-ai' | sudo tee /etc/sudoers.d/gorme-mod >/dev/null
sudo chmod 440 /etc/sudoers.d/gorme-mod
sudo visudo -cf /etc/sudoers.d/gorme-mod
sudo systemctl daemon-reload
echo "== Deneme: onnxruntime =="
~/yz_venv/bin/python -c "import onnxruntime, numpy; print('onnxruntime', onnxruntime.__version__, 'numpy', numpy.__version__)"
echo "Gomulu mod kurulumu bitti."
