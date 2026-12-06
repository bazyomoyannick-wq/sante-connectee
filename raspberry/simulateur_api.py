#!/usr/bin/env python3
"""
Simulation des 4 ESP32 par l'API REST de Django (sans matériel).

Rejoue exactement les requêtes des microcontrôleurs et VÉRIFIE chaque code HTTP :

  Scénario « passage » (valeurs normales) :
    ESP32 RFID         POST /api/accueil/scan/      {"uid": ...}                        → 200, accepte
    ESP32 température  POST /api/station/mesure/    {"capteur":"temperature", ...}      → 201
    ESP32 balance      POST /api/station/mesure/    {"capteur":"poids", ...}            → 201
    ESP32 toise        POST /api/station/mesure/    {"capteur":"taille", ...}           → 201
    ESP32 balance      GET  /api/station/resultat/                                      → 200, complet

  Scénario « erreurs » (règles côté serveur) :
    clé API fausse → 401, JSON invalide → 400, capteur inconnu → 400,
    poids/température invraisemblables → 400, mauvaise méthode → 405,
    carte inconnue → accepte=false, mesure sans patient badgé → 409

Utilisation :
    python3 simulateur_api.py --uid FA8523BE                    # les deux scénarios
    python3 simulateur_api.py --uid FA8523BE --scenario passage --poids 72.4 --taille 172 --temperature 36.8
    python3 simulateur_api.py --url http://192.168.20.143:8000 --cle cle-node-red-a-changer --uid FA8523BE
Variables d'environnement acceptées : API_URL, SANTE_API_KEY.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

VERT, ROUGE, FIN = "\033[32m", "\033[31m", "\033[0m"


class Client:
    def __init__(self, url, cle):
        self.url = url.rstrip("/")
        self.cle = cle
        self.reussis = 0
        self.echoues = 0

    def appel(self, methode, chemin, corps=None, cle=None, brut=None):
        donnees = brut if brut is not None else (json.dumps(corps).encode() if corps is not None else None)
        req = urllib.request.Request(self.url + chemin, data=donnees, method=methode,
                                     headers={"Content-Type": "application/json",
                                              "X-API-KEY": self.cle if cle is None else cle})
        try:
            with urllib.request.urlopen(req, timeout=5) as rep:
                return rep.status, self._json(rep.read())
        except urllib.error.HTTPError as e:
            return e.code, self._json(e.read())
        except (urllib.error.URLError, OSError) as e:
            print(f"{ROUGE}Serveur injoignable : {e}{FIN}")
            sys.exit(1)

    @staticmethod
    def _json(contenu):
        try:
            return json.loads(contenu or b"{}")
        except json.JSONDecodeError:
            return {}

    def verifier(self, nom, attendu, code, reponse, condition=True):
        ok = code == attendu and condition
        couleur = VERT if ok else ROUGE
        detail = reponse.get("erreur") or ""
        print(f"  {couleur}{'OK ' if ok else 'ÉCHEC'}{FIN} {nom:<48} {code} (attendu {attendu}) {detail}")
        if ok:
            self.reussis += 1
        else:
            self.echoues += 1
        return reponse


def scenario_passage(c, args):
    print("\n▶ Scénario « passage » : carte → température → balance + toise → résultat")
    r = c.verifier("ESP32 RFID : badge " + args.uid, 200, *c.appel("POST", "/api/accueil/scan/", {"uid": args.uid}))
    if not r.get("accepte"):
        print(f"  {ROUGE}La carte {args.uid} n'est associée à aucun patient : "
              f"python manage.py associer_carte {args.uid} P0001{FIN}")
        c.echoues += 1
        return
    print(f"     patient : {r['fiche']['patient_id']} – {r['fiche']['prenom']} {r['fiche']['nom']}")
    c.verifier("ESP32 température : " + str(args.temperature) + " °C", 201,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "temperature", "temperature": args.temperature}))
    c.verifier("ESP32 balance : " + str(args.poids) + " kg", 201,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "poids", "poids_kg": args.poids}))
    code, res = c.appel("GET", "/api/station/resultat/")
    c.verifier("Résultat avant la taille : complet = false", 200, code, res, res.get("complet") is False)
    c.verifier("ESP32 toise : " + str(args.taille) + " cm", 201,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "taille", "taille_cm": args.taille}))
    code, res = c.appel("GET", "/api/station/resultat/")
    attendu = round(args.poids / (args.taille / 100) ** 2, 1)
    c.verifier(f"Résultat : complet, IMC {attendu}", 200, code, res,
               res.get("complet") is True and res.get("imc") == attendu)
    print(f"     écran de la balance : {res.get('poids_kg')} kg · {res.get('taille_cm')} cm · "
          f"IMC {res.get('imc')} ({res.get('categorie_imc')})")


def scenario_erreurs(c, args):
    print("\n▶ Scénario « erreurs » : règles de validation du serveur et codes HTTP")
    c.verifier("Clé API fausse", 401,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "poids", "poids_kg": 70}, cle="mauvaise"))
    c.verifier("JSON invalide", 400, *c.appel("POST", "/api/station/mesure/", brut=b"{pas du json"))
    c.verifier("Mauvaise méthode (GET sur une route POST)", 405, *c.appel("GET", "/api/station/mesure/"))
    c.appel("POST", "/api/accueil/scan/", {"uid": args.uid})                    # patient badgé
    c.verifier("Capteur inconnu", 400,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "pouls", "pouls": 70}))
    c.verifier("Poids invraisemblable (0,8 kg : mauvaise calibration)", 400,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "poids", "poids_kg": 0.8}))
    c.verifier("Température invraisemblable (85 °C : erreur DS18B20)", 400,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "temperature", "temperature": 85}))
    c.verifier("Taille invraisemblable (20 cm)", 400,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "taille", "taille_cm": 20}))
    code, r = c.appel("POST", "/api/accueil/scan/", {"uid": "DEADBEEF"})
    c.verifier("Carte inconnue DEADBEEF → accepte = false", 200, code, r, r.get("accepte") is False)
    c.verifier("Mesure après une carte refusée → aucun patient", 409,
               *c.appel("POST", "/api/station/mesure/", {"capteur": "poids", "poids_kg": 70}))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default=os.environ.get("API_URL", "http://localhost:8000"))
    p.add_argument("--cle", default=os.environ.get("SANTE_API_KEY", "cle-node-red-a-changer"))
    p.add_argument("--uid", required=True, help="UID d'une carte associée à un patient (ex. FA8523BE)")
    p.add_argument("--scenario", choices=["passage", "erreurs", "tous"], default="tous")
    p.add_argument("--temperature", type=float, default=36.8)
    p.add_argument("--poids", type=float, default=72.4)
    p.add_argument("--taille", type=int, default=172)
    args = p.parse_args()

    c = Client(args.url, args.cle)
    print(f"Serveur : {c.url}")
    if args.scenario in ("passage", "tous"):
        scenario_passage(c, args)
    if args.scenario in ("erreurs", "tous"):
        scenario_erreurs(c, args)
    total = c.reussis + c.echoues
    couleur = VERT if c.echoues == 0 else ROUGE
    print(f"\n{couleur}{c.reussis}/{total} vérifications réussies{FIN}")
    sys.exit(0 if c.echoues == 0 else 1)


if __name__ == "__main__":
    main()
