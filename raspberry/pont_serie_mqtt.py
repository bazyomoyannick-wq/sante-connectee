#!/usr/bin/env python3
"""
Pont série → MQTT pour les microcontrôleurs sans Wi-Fi (Uno RFID, Seeeduino température).

Chaque carte branchée en USB sur le Raspberry Pi écrit une ligne JSON par mesure :
    {"capteur":"rfid","uid":"9A3F12C4"}
    {"capteur":"temperature","temperature":36.8}
    {"capteur":"poids","poids_kg":72.4}        (ESP32 en mode USB)
    {"capteur":"taille","taille_cm":176}       (ESP32 en mode USB)
Les lignes qui ne sont pas du JSON (ex. « # Balance prete ») sont ignorées.

Le pont détecte tout seul les ports (/dev/ttyACM*, /dev/ttyUSB*), même branchés
après le démarrage, et publie :
    rfid        → hopital/rfid/uid             {"uid": "...", "lecteur": "accueil-uno"}
    temperature → hopital/triage/temperature   {"temperature": 36.8}
    poids       → hopital/triage/poids         {"poids_kg": 72.4}
    taille      → hopital/triage/taille        {"taille_cm": 176}

Il renvoie aussi au lecteur RFID la décision de Django (« OK » / « REFUS »)
reçue sur hopital/triage/patient, pour allumer la LED verte ou rouge de l'Uno.

Mode d'envoi (variable d'environnement ENVOI, dans /etc/sante_connectee.env) :
    ENVOI=mqtt  (défaut) : publication MQTT, Node-RED fait le lien avec Django
    ENVOI=api            : appel direct de l'API REST de Django (HTTP), sans Node-RED
        API_URL=http://localhost:8000      SANTE_API_KEY=<même clé que django/.env>

Utilisation :
    python3 pont_serie_mqtt.py                 # détection automatique
    python3 pont_serie_mqtt.py --ports /dev/ttyACM0 /dev/ttyACM1
Prérequis : sudo usermod -aG dialout $USER  (puis se reconnecter)
"""
import argparse
import glob
import json
import os
import threading
import time
import urllib.error
import urllib.request

import serial

from mqtt_commun import creer_client

VITESSE = 115200
ROUTES = {
    "rfid": ("hopital/rfid/uid", lambda d: {"uid": d["uid"], "lecteur": "accueil-uno"}),
    "temperature": ("hopital/triage/temperature", lambda d: {"temperature": d["temperature"]}),
    "poids": ("hopital/triage/poids", lambda d: {"poids_kg": d["poids_kg"]}),
    "taille": ("hopital/triage/taille", lambda d: {"taille_cm": d["taille_cm"]}),
}

ENVOI = os.environ.get("ENVOI", "mqtt").lower()
API_URL = os.environ.get("API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.environ.get("SANTE_API_KEY", "cle-node-red-a-changer")
API_ROUTES = {
    "rfid": ("/api/accueil/scan/", lambda d: {"uid": d["uid"]}),
    "temperature": ("/api/station/mesure/", lambda d: {"capteur": "temperature", "temperature": d["temperature"]}),
    "poids": ("/api/station/mesure/", lambda d: {"capteur": "poids", "poids_kg": d["poids_kg"]}),
    "taille": ("/api/station/mesure/", lambda d: {"capteur": "taille", "taille_cm": d["taille_cm"]}),
}

ports_ouverts = {}          # chemin → objet Serial
ports_rfid = set()          # ports qui ont envoyé une carte (destinataires de OK/REFUS)
verrou = threading.Lock()


def appeler_api(chemin_api, contenu):
    """POST JSON vers Django ; retourne (code HTTP, réponse JSON)."""
    requete = urllib.request.Request(
        API_URL + chemin_api, data=json.dumps(contenu).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-API-KEY": API_KEY},
    )
    try:
        with urllib.request.urlopen(requete, timeout=5) as rep:
            return rep.status, json.loads(rep.read() or b"{}")
    except urllib.error.HTTPError as erreur:
        try:
            return erreur.code, json.loads(erreur.read() or b"{}")
        except json.JSONDecodeError:
            return erreur.code, {}
    except (urllib.error.URLError, OSError) as erreur:
        return 0, {"erreur": str(erreur)}


def envoyer_par_api(chemin, donnees):
    chemin_api, construire = API_ROUTES[donnees["capteur"]]
    code, reponse = appeler_api(chemin_api, construire(donnees))
    print(f"[{chemin}] {donnees['capteur']} → API {chemin_api} : {code} {reponse.get('erreur', '')}")
    if donnees["capteur"] == "rfid":
        # Réponse directe de Django : LED verte ou rouge sur l'Uno
        accepte = code == 200 and reponse.get("accepte", False)
        with verrou:
            port = ports_ouverts.get(chemin)
        if port:
            try:
                port.write(b"OK\n" if accepte else b"REFUS\n")
            except serial.SerialException:
                pass


def traiter_ligne(client, chemin, ligne):
    if not ligne.startswith("{"):
        if ligne:
            print(f"[{chemin}] {ligne}")
        return
    try:
        donnees = json.loads(ligne)
        topic, construire = ROUTES[donnees["capteur"]]
        message = construire(donnees)
    except (json.JSONDecodeError, KeyError, TypeError) as erreur:
        print(f"[{chemin}] ligne ignorée ({erreur}) : {ligne}")
        return
    if ENVOI == "api":
        envoyer_par_api(chemin, donnees)
        return
    if donnees["capteur"] == "rfid":
        with verrou:
            ports_rfid.add(chemin)
    client.publish(topic, json.dumps(message), qos=1)
    print(f"[{chemin}] {donnees['capteur']} → {topic} {message}")


def lire_port(client, chemin):
    try:
        port = serial.Serial(chemin, VITESSE, timeout=1)
    except serial.SerialException as erreur:
        print(f"[{chemin}] ouverture impossible : {erreur}")
        return
    with verrou:
        ports_ouverts[chemin] = port
    print(f"[{chemin}] ouvert à {VITESSE} bauds")
    try:
        while True:
            brut = port.readline()
            if brut:
                traiter_ligne(client, chemin, brut.decode("utf-8", errors="replace").strip())
    except (serial.SerialException, OSError):
        print(f"[{chemin}] débranché")
    finally:
        with verrou:
            ports_ouverts.pop(chemin, None)
            ports_rfid.discard(chemin)
        try:
            port.close()
        except Exception:
            pass


def reponse_django(_client, _userdata, msg):
    """hopital/triage/patient → « OK » ou « REFUS » vers le(s) lecteur(s) RFID."""
    try:
        accepte = json.loads(msg.payload).get("accepte", False)
    except (json.JSONDecodeError, AttributeError):
        return
    commande = b"OK\n" if accepte else b"REFUS\n"
    with verrou:
        cibles = [ports_ouverts[c] for c in ports_rfid if c in ports_ouverts]
    for port in cibles:
        try:
            port.write(commande)
        except serial.SerialException:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ports", nargs="*", help="ports à utiliser (défaut : détection automatique)")
    args = parser.parse_args()

    print(f"[PONT] Mode d'envoi : {ENVOI.upper()}" + (f" ({API_URL})" if ENVOI == "api" else ""))
    client = creer_client("pont-serie-mqtt")
    client.on_message = reponse_django
    # (ré)abonnement à chaque connexion au broker, y compris après une coupure
    client.on_connect = lambda c, *_: c.subscribe("hopital/triage/patient", qos=1)
    client.subscribe("hopital/triage/patient", qos=1)

    print("[PONT] En attente des cartes USB… (Ctrl+C pour quitter)")
    try:
        while True:
            candidats = args.ports or sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
            for chemin in candidats:
                with verrou:
                    deja = chemin in ports_ouverts
                if not deja:
                    threading.Thread(target=lire_port, args=(client, chemin), daemon=True).start()
            time.sleep(3)
    except KeyboardInterrupt:
        print("\n[PONT] Arrêt.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
