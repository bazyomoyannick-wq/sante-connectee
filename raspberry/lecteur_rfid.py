#!/usr/bin/env python3
"""
Lecteur RFID RC522 branché sur le Raspberry Pi (SPI).
Publie l'UID de chaque carte présentée sur le topic hopital/rfid/uid.

Câblage RC522 → Raspberry Pi (numéros de broches physiques) :
    SDA  → 24 (GPIO8 / CE0)     SCK  → 23 (GPIO11)
    MOSI → 19 (GPIO10)          MISO → 21 (GPIO9)
    IRQ  → non branché          GND  → 6
    RST  → 22 (GPIO25)          3.3V → 1   (jamais sur 5 V !)

Activer le SPI : sudo raspi-config → Interface Options → SPI.

Utilisation :
    python3 lecteur_rfid.py              # lecture réelle
    python3 lecteur_rfid.py --simuler    # tape un UID au clavier (sans matériel)
"""
import argparse
import json
import time
from datetime import datetime, timezone

from mqtt_commun import creer_client

TOPIC = "hopital/rfid/uid"
DELAI_MEME_CARTE = 3  # secondes : évite d'envoyer 10 fois la même carte


def publier(client, uid):
    message = {"uid": uid, "lecteur": "accueil-1", "horodatage": datetime.now(timezone.utc).isoformat()}
    client.publish(TOPIC, json.dumps(message), qos=1)
    print(f"[RFID] Carte {uid} publiée sur {TOPIC}")


def boucle_materielle(client):
    import RPi.GPIO as GPIO
    from mfrc522 import MFRC522

    lecteur = MFRC522()
    dernier_uid, dernier_temps = None, 0.0
    print("[RFID] En attente d'une carte… (Ctrl+C pour quitter)")
    try:
        while True:
            statut, _ = lecteur.MFRC522_Request(lecteur.PICC_REQIDL)
            if statut == lecteur.MI_OK:
                statut, uid = lecteur.MFRC522_Anticoll()
                if statut == lecteur.MI_OK:
                    # 4 premiers octets = UID (le 5e est une somme de contrôle)
                    uid_hex = "".join(f"{octet:02X}" for octet in uid[:4])
                    maintenant = time.time()
                    if uid_hex != dernier_uid or maintenant - dernier_temps > DELAI_MEME_CARTE:
                        publier(client, uid_hex)
                        dernier_uid, dernier_temps = uid_hex, maintenant
            time.sleep(0.1)
    finally:
        GPIO.cleanup()


def boucle_simulee(client):
    print("[RFID] Mode simulation : tapez un UID (ex. 9A3F12C4) puis Entrée. Ctrl+C pour quitter.")
    while True:
        uid = input("UID > ").strip().upper().replace(":", "").replace(" ", "")
        if uid:
            publier(client, uid)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--simuler", action="store_true", help="saisir les UID au clavier")
    args = parser.parse_args()

    client = creer_client("lecteur-rfid-accueil")
    try:
        boucle_simulee(client) if args.simuler else boucle_materielle(client)
    except (KeyboardInterrupt, EOFError):
        print("\n[RFID] Arrêt.")
    finally:
        client.loop_stop()
        client.disconnect()
