"""
Connexion MQTT partagée par les trois scripts (compatible paho-mqtt 1.x et 2.x).

Variables d'environnement (ou fichier /etc/sante_connectee.env avec systemd) :
    MQTT_HOTE        (défaut : localhost)
    MQTT_PORT        (défaut : 1883)
    MQTT_UTILISATEUR (défaut : sante)
    MQTT_MDP         (défaut : vide = connexion anonyme)
"""
import os
import time

import paho.mqtt.client as mqtt


def creer_client(identifiant):
    try:  # paho-mqtt 2.x
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=identifiant)
    except AttributeError:  # paho-mqtt 1.x
        client = mqtt.Client(client_id=identifiant)

    utilisateur = os.environ.get("MQTT_UTILISATEUR", "sante")
    mdp = os.environ.get("MQTT_MDP", "")
    if mdp:
        client.username_pw_set(utilisateur, mdp)

    hote = os.environ.get("MQTT_HOTE", "localhost")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    while True:
        try:
            client.connect(hote, port, keepalive=30)
            break
        except OSError as erreur:
            print(f"[MQTT] Connexion à {hote}:{port} impossible ({erreur}), nouvel essai dans 5 s")
            time.sleep(5)
    client.loop_start()  # reconnexion automatique en arrière-plan
    print(f"[MQTT] Connecté à {hote}:{port} en tant que {identifiant}")
    return client
