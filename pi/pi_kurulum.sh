#!/bin/bash
# Pi'de bir kez çalıştırılır: MQTT broker'ı (Mosquitto) ve IoT servisini kurar.
set -e
sudo apt-get update
sudo apt-get install -y mosquitto mosquitto-clients python3-paho-mqtt
sudo cp ~/mosquitto-gorme.conf /etc/mosquitto/conf.d/gorme.conf
sudo cp ~/gorme-iot.service /etc/systemd/system/gorme-iot.service
sudo systemctl daemon-reload
sudo systemctl enable mosquitto gorme-iot
sudo systemctl restart mosquitto
sudo systemctl restart gorme-iot
echo "Kurulum bitti. Durum:"
systemctl is-active mosquitto gorme-iot
