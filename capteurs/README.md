# Capteurs réels : 4 microcontrôleurs

Chaque capteur a son propre microcontrôleur. Les deux **ESP32** envoient leurs mesures par **Wi-Fi/MQTT**. L'**Uno** et le **Seeeduino**, qui n'ont pas de Wi-Fi, sont branchés en **USB sur le Raspberry Pi**, et un petit programme (`raspberry/pont_serie_mqtt.py`) relaie leurs messages sur MQTT.

```
 Arduino Uno + RC522 ──USB──┐
                            ├─► pont_serie_mqtt.py ─┐
 Seeeduino + DS18B20 ──USB──┘   (sur le Pi)         │
                                                    ├─► Mosquitto ─► Node-RED ─► PostgreSQL / Django
 ESP32 + HX711 (poids) ─────────── Wi-Fi ───────────┤
 ESP32 + HC-SR04 (taille) ──────── Wi-Fi ───────────┘
```

**Qui reçoit les mesures ?** Le dernier patient qui a badgé sa carte, s'il l'a fait il y a moins de **5 minutes** (durée réglable dans le nœud *Configuration* de Node-RED). Une carte refusée efface le patient courant, pour qu'aucune mesure n'aille au mauvais dossier.

**Déroulement pour un patient :**
1. Il badge sa carte sur l'Uno : LED verte et bip court (refusée : LED rouge et bip long). La page **Accueil** affiche sa fiche.
2. Il glisse la sonde DS18B20 sous l'aisselle. Le Seeeduino affiche « … » pendant la stabilisation, puis « OK » quand la mesure est envoyée (environ 10 s de stabilité au-dessus de 34 °C).
3. Il monte sur la balance, sous la toise. Le poids est envoyé dès qu'il est stable, la taille aussi.
4. La page Accueil et le tableau de bord se mettent à jour en quelques secondes.

Chaque carte n'envoie **qu'une mesure par passage**. Elle se « réarme » quand la personne descend de la balance (< 5 kg), quitte la toise ou retire la sonde (< 32 °C).

## Messages (une ligne JSON par mesure)

| Carte | Message | Topic MQTT |
|---|---|---|
| Uno (RFID) | `{"capteur":"rfid","uid":"9A3F12C4"}` | `hopital/rfid/uid` (via le pont) |
| Seeeduino | `{"capteur":"temperature","temperature":36.8}` | `hopital/triage/temperature` (via le pont) |
| ESP32 poids | `{"capteur":"poids","poids_kg":72.4}` | `hopital/triage/poids` |
| ESP32 taille | `{"capteur":"taille","taille_cm":176}` | `hopital/triage/taille` |
| Pi → Uno | `OK` ou `REFUS` | reçu sur `hopital/triage/patient` |

Les lignes qui commencent par `#` sont des messages de mise au point, ignorés par le pont.

## 1. Arduino Uno + RC522 → `rfid_uno/`

Le câblage est le même que dans ton code de test :

| RC522 | SDA | SCK | MOSI | MISO | RST | 3.3V | GND |
|---|---|---|---|---|---|---|---|
| Uno | 10 | 13 | 11 | 12 | 9 | **3.3V** | GND |

En option, ajoute une LED verte sur la broche 7 et une LED rouge sur la broche 6 (chacune avec une résistance de 220 Ω), et un buzzer actif sur la broche 5. La LED intégrée (13) n'est pas utilisable, car la broche 13 sert d'horloge SPI au RC522.

⚠️ Le port série passe de 9600 à **115200** bauds, comme pour les autres cartes.

## 2. Seeeduino + DS18B20 + OLED → `temperature_seeeduino/`

C'est ton code thermomètre (DS18B20 sur **D2**, OLED en `0x3C`), complété par la détection de stabilité et l'envoi JSON. Garde la **résistance de 4,7 kΩ** entre DATA et 3,3 V.

## 3. ESP32 + HX711 → `poids_esp32/`

C'est ton code pèse-poids (DOUT = GPIO16, SCK = GPIO4), complété par le Wi-Fi/MQTT et la détection d'une pesée stable.
1. Lance d'abord `calibration_balance/` pour obtenir `FACTEUR_BALANCE`. Le `-2020` de ton test correspond à une cellule de 1 kg, pas à un pèse-personne.
2. Le **plateau doit être vide** au démarrage, pour la tare.

## 4. ESP32 + HC-SR04 → `taille_esp32/`

C'est ton code ultrason (TRIG = GPIO5, ECHO = GPIO18, moyenne de 5 mesures), complété par la toise et le Wi-Fi/MQTT.
- Le capteur est fixé **au-dessus de la tête et pointe vers le sol**. Mesure la distance capteur → sol (ou capteur → plateau de la balance) et inscris-la dans `HAUTEUR_CAPTEUR_CM`.
- ⚠️ **ECHO sort du 5 V** : ajoute un pont diviseur ECHO → 1 kΩ → GPIO18 → 2 kΩ → GND.

## Configuration des deux ESP32

En haut de chaque programme :

```cpp
const bool UTILISER_WIFI     = true;
const char* WIFI_SSID        = "NOM_DU_WIFI";
const char* WIFI_MDP         = "MOT_DE_PASSE_WIFI";
const char* MQTT_HOTE        = "192.168.20.143";   // hostname -I sur le Pi
const char* MQTT_UTILISATEUR = "";                 // "" si Mosquitto est anonyme
const char* MQTT_MDP         = "";
```

**Si le Wi-Fi de l'école bloque les échanges entre appareils**, mets `UTILISER_WIFI = false` et branche l'ESP32 en USB sur le Pi : le pont série s'en occupe comme pour l'Uno. Ne fais pas les deux à la fois, sinon chaque mesure serait envoyée deux fois.

## Côté Raspberry Pi

**a) Mosquitto doit accepter les connexions venant du réseau** (pour les ESP32). Par défaut, Mosquitto 2 n'écoute que localhost. Crée `/etc/mosquitto/conf.d/sante.conf` :

```
listener 1883
allow_anonymous true
```

Si tu veux un mot de passe, remplace la 2e ligne par `allow_anonymous false` et `password_file /etc/mosquitto/passwd`, puis crée l'utilisateur avec `sudo mosquitto_passwd -c /etc/mosquitto/passwd sante`. Redémarre ensuite :

```bash
sudo systemctl restart mosquitto
```

Mets les **mêmes identifiants** dans les ESP32, dans Node-RED (nœud *Mosquitto local*, onglet Security) et dans le pont (`export MQTT_MDP=…`).

**b) Autoriser l'accès aux ports USB, puis lancer le pont :**

```bash
sudo usermod -aG dialout yannick        # une seule fois, puis se déconnecter / reconnecter
cd ~/sante_connectee/raspberry && source ../venv/bin/activate
pip install pyserial
python pont_serie_mqtt.py
```

Le pont détecte tout seul l'Uno et le Seeeduino (`/dev/ttyACM*`, `/dev/ttyUSB*`), même s'ils sont branchés après son démarrage. Chaque message reçu s'affiche, par exemple `rfid → hopital/rfid/uid {...}`.

Pour un démarrage automatique :

```bash
sudo cp services/sante-pont-serie.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now sante-pont-serie
```

**c) Django : nouveaux champs poids/taille et suppression des données simulées**

```bash
cd ~/sante_connectee/django
python manage.py migrate
python manage.py purger_mesures --simulation
```

**d) Arrêter les anciens scripts** (simulateur, RFID sur le Pi) :

```bash
sudo systemctl disable --now sante-simulateur-patients sante-lecteur-rfid sante-capteur-ds18b20 2>/dev/null
```

**e) Node-RED** : supprime les onglets *Accueil RFID* et *Signes vitaux*, importe `nodered/flux_sante_connectee.json`, vérifie les identifiants PostgreSQL et MQTT, puis déploie.

**f) Associer les vraies cartes.** Badge une carte : elle sera refusée, et son UID apparaîtra dans le pont et dans le **Journal RFID** de Django. Associe-la ensuite à un patient :

```bash
python manage.py associer_carte <UID> P0001
```

## Vérifier, carte par carte

| Où regarder | Ce qu'on doit voir |
|---|---|
| Terminal du pont | `[/dev/ttyACM0] rfid → hopital/rfid/uid …` quand une carte est badgée |
| Uno | LED verte et bip (carte connue), ou LED rouge (inconnue) |
| Node-RED, *Accueil RFID* | `Réponse à la station` : « 9A3F12C4 → P0001 » |
| Node-RED, *Signes vitaux* | `Associer au patient courant` : « P0001 ← 72.4 kg » |
| Moniteur série des ESP32 | `# Pesee 72.4 kg publiee`, `# Taille 176 cm publiee` |
| Page Accueil (`:8000/accueil/`) | fiche mise à jour avec le poids, la taille et la température |

## Dépannage

| Symptôme | Cause probable |
|---|---|
| Statut « ignoré : aucun patient badgé » | Aucune carte acceptée depuis 5 min : badge d'abord, puis mesure |
| Le pont n'ouvre pas le port (`Permission denied`) | `usermod -aG dialout` pas fait, ou session pas rouverte |
| Rien ne s'affiche dans le pont pour l'Uno | Moniteur série de l'IDE Arduino encore ouvert (un seul programme peut utiliser le port), ou vitesse ≠ 115200 |
| ESP32 : `# MQTT echec (code 5)` | Identifiants MQTT refusés |
| ESP32 : `# MQTT echec (code -2)` | Mosquitto injoignable : `listener 1883` manquant, mauvaise IP, ou Wi-Fi de l'école qui isole les appareils |
| Poids négatif ou incohérent | Refaire `calibration_balance` |
| Taille incohérente | `HAUTEUR_CAPTEUR_CM` mal mesurée, ou ECHO sans pont diviseur |
| Température jamais envoyée | Sonde < 34 °C (pas au contact), ou valeurs qui bougent encore (attendre la stabilité) |

Ce montage est un prototype pédagogique, pas un dispositif médical homologué.
