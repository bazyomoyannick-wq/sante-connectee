#!/usr/bin/env python3
"""
Capteur de température DS18B20 (1-Wire) sur le Raspberry Pi.
Publie la température toutes les 5 s sur hopital/triage/temperature.
Node-RED l'attribue au dernier patient identifié par carte RFID.

Câblage DS18B20 → Raspberry Pi :
    Rouge (VDD)   → 3.3 V (broche 1)
    Noir  (GND)   → GND   (broche 9)
    Jaune (DATA)  → GPIO4 (broche 7)
    Résistance de rappel de 4,7 kΩ entre DATA et 3.3 V.

Activer le 1-Wire : sudo raspi-config → Interface Options → 1-Wire, puis redémarrer.
Vérifier : ls /sys/bus/w1/devices/   (un dossier 28-xxxxxxxxxxxx doit apparaître)

Utilisation :
    python3 capteur_ds18b20.py
    python3 capteur_ds18b20.py --simuler    # valeurs aléatoires sans capteur
"""
import argparse
import glob
import json
import random
import time
from datetime import datetime, timezone

from mqtt_commun import creer_client

TOPIC = "hopital/triage/temperature"


def trouver_capteur():
    dossiers = glob.glob("/sys/bus/w1/devices/28-*")
    if not dossiers:
        raise SystemExit("Aucun DS18B20 détecté : vérifiez le câblage et l'activation du 1-Wire.")
    return dossiers[0] + "/w1_slave"


def lire_temperature(fichier):
    """Retourne la température en °C, ou None si la lecture est invalide (CRC)."""
    for _ in range(3):
        with open(fichier) as f:
            lignes = f.readlines()
        if lignes and lignes[0].strip().endswith("YES") and "t=" in lignes[1]:
            return int(lignes[1].split("t=")[1]) / 1000.0
        time.sleep(0.2)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--simuler", action="store_true")
    parser.add_argument("--intervalle", type=float, default=5.0)
    args = parser.parse_args()

    fichier = None if args.simuler else trouver_capteur()
    client = creer_client("capteur-ds18b20-triage")
    print(f"[DS18B20] Publication sur {TOPIC} toutes les {args.intervalle} s")
    try:
        while True:
            temp = round(random.gauss(36.9, 0.4), 2) if args.simuler else lire_temperature(fichier)
            # 85 °C = valeur de mise sous tension du DS18B20 : lecture à ignorer.
            if temp is not None and temp != 85.0:
                message = {
                    "temperature": round(temp, 2),
                    "capteur": "ds18b20",
                    "horodatage": datetime.now(timezone.utc).isoformat(),
                }
                client.publish(TOPIC, json.dumps(message))
                print(f"[DS18B20] {temp:.2f} °C")
            time.sleep(args.intervalle)
    except KeyboardInterrupt:
        print("\n[DS18B20] Arrêt.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
