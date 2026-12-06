# API REST – Santé connectée

Les capteurs peuvent envoyer leurs données **directement à Django en HTTP**, en plus de MQTT et Node-RED.
Toutes les requêtes des capteurs portent l'en-tête :

```
X-API-KEY: <clé API de l'hôpital>   (python manage.py creer_hopital --liste)
Content-Type: application/json
```

Adresse de base : `http://192.168.20.143:8000`

## Principe

Les capteurs ne connaissent pas le patient. **La clé API désigne l'hôpital**, et Django attribue chaque mesure au **dernier patient dont la carte RFID a été acceptée dans ce même hôpital**, s'il a badgé il y a moins de 5 minutes. Une carte refusée annule le patient en cours. Deux hôpitaux peuvent donc utiliser leur station en même temps.

## Points d'accès

| Méthode | URL | Envoyé par | Corps | Réponse |
|---|---|---|---|---|
| POST | `/api/accueil/scan/` | Uno RFID (via le pont) | `{"uid": "FA8523BE"}` | `200` `{"accepte": true, "fiche": {...}}` ou `{"accepte": false}` |
| POST | `/api/station/mesure/` | Seeeduino (via le pont) | `{"capteur": "temperature", "temperature": 36.8}` | `201` mesure enregistrée |
| POST | `/api/station/mesure/` | ESP32 balance | `{"capteur": "poids", "poids_kg": 72.4}` | `201` |
| POST | `/api/station/mesure/` | ESP32 toise | `{"capteur": "taille", "taille_cm": 172}` | `201` |
| GET | `/api/station/resultat/` | ESP32 balance (écran) | – | `{"complet": true, "poids_kg": 72.4, "taille_cm": 172, "imc": 24.5, "categorie_imc": "Poids normal"}` |
| GET | `/api/station/patient/` | test / démo | – | patient actuellement à la station |
| GET | `/api/patients/P0001/` | pages web | – | fiche JSON du patient |

`complet` devient `true` quand le poids **et** la taille ont été mesurés depuis le badge : l'IMC est alors calculé avec les deux nouvelles valeurs.

## Codes de réponse

| Code | Signification |
|---|---|
| 200 / 201 | OK / mesure enregistrée |
| 400 | JSON invalide, capteur inconnu ou valeur invraisemblable (ex. poids < 2 kg, température > 45 °C) |
| 401 | clé API absente ou fausse |
| 409 | aucun patient badgé depuis 5 minutes |

## Choisir MQTT ou API

| Appareil | Réglage |
|---|---|
| Pont série (Uno, Seeeduino) | `ENVOI=api` ou `ENVOI=mqtt` dans `/etc/sante_connectee.env`, puis `sudo systemctl restart sante-pont-serie` |
| ESP32 balance | `const bool ENVOI_PAR_API = true;` (false = MQTT) |
| ESP32 toise | `const bool ENVOI_PAR_API = true;` (false = MQTT) |

Utilise **un seul mode à la fois par appareil**, sinon chaque mesure serait enregistrée deux fois.

## Tester avec Postman ou curl

Importe `postman_sante_connectee.json` dans Postman, ou en ligne de commande :

```bash
CLE=cle-node-red-a-changer
curl -X POST http://192.168.20.143:8000/api/accueil/scan/ -H "X-API-KEY: $CLE" -H "Content-Type: application/json" -d '{"uid":"FA8523BE"}'
curl -X POST http://192.168.20.143:8000/api/station/mesure/ -H "X-API-KEY: $CLE" -H "Content-Type: application/json" -d '{"capteur":"poids","poids_kg":72.4}'
curl -X POST http://192.168.20.143:8000/api/station/mesure/ -H "X-API-KEY: $CLE" -H "Content-Type: application/json" -d '{"capteur":"taille","taille_cm":172}'
curl http://192.168.20.143:8000/api/station/resultat/ -H "X-API-KEY: $CLE"
```

## Règles du projet « microcontrôleur et serveur » appliquées

| Règle | Où |
|---|---|
| **Vérification côté utilisateur** | ESP32 : valeur plausible et stable avant l'envoi (UID ≥ 8 caractères, température 34–43 °C, poids ≤ 300 kg, taille 50–230 cm). Page web : champs `min`/`max` de la saisie manuelle. |
| **Vérification côté serveur** | Django refait tous les contrôles (`400` + message), même si l'appareil ou le formulaire a été contourné. |
| **Comptes admin et utilisateur** | Pages du personnel protégées par `/connexion/`. *Utilisateur* : consulter, saisir, acquitter. *Administrateur* : en plus, supprimer, historique des suppressions, `/admin/` limité à son hôpital. Comptes patients : seulement « Mon dossier ». Chaque compte appartient à un seul hôpital. |
| **Historique de suppression** | Toute suppression (page web ou `/admin/`) est enregistrée dans la table `suppressions` : date, auteur, objet, copie des données. Page `/suppressions/` (administrateur). |
| **Vérification des codes HTTP** | Chaque ESP32 lit le code renvoyé (201, 400, 401, 409, réseau) et réagit ; l'API renvoie 200/201/400/401/403/404/405/409. |
| **Feedback** | ESP32 : LED, buzzer, écrans OLED/LCD. Web : messages de succès/erreur après chaque action. |
| **Simulation (script + Postman)** | `raspberry/simulateur_api.py` (15 vérifications automatiques) et `postman_sante_connectee.json` (tests de codes HTTP, dossiers « Passage » et « Erreurs »). |

### Comptes du personnel

```bash
python manage.py creer_compte_personnel chef --mdp Admin2026x --admin      # administrateur
python manage.py creer_compte_personnel infirmiere --mdp Infirmiere2026    # utilisateur
```

## Plusieurs hôpitaux

Une seule application, une seule base : chaque hôpital a **ses comptes, ses patients, ses docteurs, ses cartes, sa clé API, son nom, sa couleur et son logo**. Un compte ne voit jamais les données d'un autre hôpital (pages, API, `/admin/`, « Mon dossier »). Il n'y a pas de super-administrateur : chaque hôpital est créé une fois en ligne de commande, puis géré par son propre administrateur.

```bash
python manage.py creer_hopital "Clinique Sud" clinique-sud --couleur "#8a1c2b" --admin admin.sud --mdp SudAdmin2026
python manage.py creer_hopital --liste                                     # codes et clés API
python manage.py peupler --hopital clinique-sud                             # patients fictifs
python manage.py associer_carte C0FFEE01 P0001 --hopital clinique-sud
python manage.py creer_compte_personnel inf.sud --mdp InfSud2026 --hopital clinique-sud
python manage.py creer_compte_patient P0001 sami --hopital clinique-sud
```

| Élément | Propre à chaque hôpital |
|---|---|
| Connexion du personnel | `http://<IP>:8000/connexion/?h=clinique-sud` (nom et logo affichés) |
| « Mon dossier » | `http://<IP>:8000/mon-dossier/connexion/?h=clinique-sud` |
| ESP32 | `API_KEY` = clé API de l'hôpital |
| Patient_ID | P0001 peut exister dans chaque hôpital |
| Carte RFID | une carte n'appartient qu'à un hôpital ; badgée ailleurs, elle est refusée |
| Nom, couleur, logo | `/admin/` → « Mon hôpital » (administrateur de l'hôpital) |

Les données existantes (avant cette version) sont placées dans « Hôpital principal » (code `principal`), dont la clé API reste celle du `.env` : les ESP32 déjà programmés continuent de fonctionner.

## Relier un équipement acheté à son hôpital (appairage)

| Étape | Qui | Quoi |
|---|---|---|
| 1 | Administrateur de l'hôpital | `/admin/` → **Appareils** → Ajouter (nom, type). Un **code d'activation** de 8 caractères s'affiche (valable 7 jours, une seule fois). |
| 2 | Technicien, avec un téléphone | L'ESP32 neuf crée le Wi-Fi **Sante-XXXX** (mot de passe `sante1234`). On s'y connecte : la page de configuration s'ouvre (sinon `http://192.168.4.1`). « Configure WiFi » → Wi-Fi de l'hôpital + mot de passe + adresse du serveur + code → **Save**. |
| 3 | ESP32 | `POST /api/appareils/activer/ {"code","mac","type"}` → `201 {"cle", "hopital", "appareil"}`. La clé est rangée dans la mémoire de l'ESP32 (Preferences). |
| 4 | ESP32 | Chaque requête envoie `X-API-KEY: <clé de l'appareil>`. Django connaît l'hôpital **et** l'appareil (dernière connexion, IP, MAC visibles dans `/admin/`). |

Codes de `/api/appareils/activer/` : `201` activé · `400` JSON ou code manquant · `404` code inconnu, déjà utilisé ou expiré · `409` code prévu pour un autre type d'appareil · `405` mauvaise méthode.
`GET /api/appareils/moi/` (avec la clé) : `200` clé valide · `401` appareil désactivé ou remplacé.

**Changement de Wi-Fi** : le Wi-Fi enregistré ne répond plus pendant 20 s → l'ESP32 rouvre **Sante-XXXX** ; on choisit le nouveau Wi-Fi en laissant le code vide. La clé est conservée : ni reprogrammation, ni nouvelle activation. Wi-Fi perdu pendant le fonctionnement → redémarrage après 2 minutes, puis même chose.
**Bouton BOOT maintenu 5 s** → portail de configuration (changer de Wi-Fi, d'adresse de serveur ou entrer un nouveau code).
**Appareil perdu, volé ou remplacé** : décocher « Actif » ou action « Générer un nouveau code » : son ancienne clé est refusée (`401`) et il redemande un code.

La clé de l'hôpital (`creer_hopital --liste`) reste acceptée pour Node-RED, le simulateur et Postman.

## Node-RED en plus de l'API (version Raspberry Pi)

Les ESP32 envoient toujours leurs données à Django par l'API. Node-RED (`nodered/flux_supervision.json`) lit PostgreSQL toutes les 2 à 30 s, sans rien modifier, et pour **chaque hôpital** :

| Onglet | Lit | Publie en MQTT |
|---|---|---|
| Supervision – Accueil RFID | table `passages` (carte acceptée / refusée) | `hopital/<code>/accueil/patient`, `hopital/<code>/accueil/refus` |
| Supervision – Mesures et alertes | tables `mesures` (+ IMC recalculé) et `alertes` | `hopital/<code>/mesures`, `hopital/<code>/alertes` |
| Supervision – État de la station | dernier badge, température, poids, taille, alertes ouvertes | `hopital/<code>/etat` (message retenu) |

Page web : `http://<IP du Pi>:1880/supervision` (tous les hôpitaux) ou `…/supervision?h=clinique-sud`.
Écouter les messages : `mosquitto_sub -h localhost -u sante -P sante2026 -t 'hopital/#' -v`.

## Niveau 1 : règles d'un vrai hôpital

| Règle | Où | Détail |
|---|---|---|
| Journal des consultations | menu « Accès aux dossiers » (administrateur), fiche patient | qui a ouvert ou modifié quel dossier, quand, depuis quelle IP ; non modifiable, même dans /admin/ |
| Verrouillage | toutes les pages de connexion | 5 mots de passe erronés en 15 min → identifiant bloqué 15 min ; déblocage : /admin/ → Utilisateurs → action « Débloquer » |
| Déconnexion automatique | toutes les pages | après 15 min sans action (`INACTIVITE_MINUTES` dans `.env`) ; les rafraîchissements automatiques ne comptent pas |
| Gestion par le personnel | « + Nouveau patient », fiche patient, menu « Rendez-vous » | patient (Patient_ID automatique), carte RFID, accès Mon dossier, rendez-vous (30 min d'écart par médecin), annulation |
| Validation des mesures | fiche patient, tableau de bord « À valider » | mesure d'appareil = à valider ; saisie manuelle = validée par son auteur ; le patient ne voit que les mesures validées |
| Sauvegarde | `python manage.py sauvegarder`, `sauvegarder.bat` | fichier .sql daté, 14 gardés ; `python manage.py restaurer <fichier> --oui` |
