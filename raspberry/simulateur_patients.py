#!/usr/bin/env python3
"""
Simulation de 100 objets virtuels (moniteurs patients) via MQTT.

Chaque patient P0001…P0100 publie ses signes vitaux sur
    hopital/patients/<Patient_ID>/vitaux
Message : {"systolique":128,"diastolique":82,"pouls":74,"spo2":97,"temperature":36.9,"horodatage":"..."}

Améliorations par rapport à un simple mosquitto_pub aléatoire :
  * profil par patient (normal, hypertendu, fiévreux, insuffisant respiratoire…) ;
  * valeurs qui évoluent doucement (marche aléatoire ramenée vers la valeur de base) ;
  * épisodes aigus occasionnels (crise hypertensive, pic de fièvre, désaturation) ;
  * aucune donnée nominative dans les messages : seulement le Patient_ID.

Utilisation :
    python3 simulateur_patients.py                       # 100 patients, toutes les 30 s
    python3 simulateur_patients.py --intervalle 10 --nombre 20
    python3 simulateur_patients.py --une-fois --sec      # un seul cycle affiché, sans MQTT (test)
"""
import argparse
import json
import random
import time
from datetime import datetime, timezone

PROFILS = {
    #  nom            sys  dia  pouls spo2  temp  poids du tirage
    "normal":        (118, 76, 72, 98, 36.8, 55),
    "hypertendu":    (152, 95, 78, 97, 36.8, 20),
    "fievreux":      (122, 78, 96, 96, 38.4, 10),
    "respiratoire":  (128, 80, 92, 92, 37.2, 8),
    "hypotendu":     (95, 60, 88, 97, 36.6, 7),
}
EPISODES = {
    "crise_hypertensive": {"systolique": 45, "diastolique": 25, "pouls": 15},
    "pic_fievre": {"temperature": 1.8, "pouls": 20},
    "desaturation": {"spo2": -8, "pouls": 18},
}
LIMITES = {
    "systolique": (70, 230), "diastolique": (40, 140), "pouls": (35, 180),
    "spo2": (75, 100), "temperature": (34.5, 41.5),
}


class PatientVirtuel:
    def __init__(self, code, rng):
        self.code = code
        self.rng = rng
        noms, valeurs = zip(*PROFILS.items())
        self.profil = rng.choices(noms, weights=[v[5] for v in valeurs])[0]
        s, d, p, o, t, _ = PROFILS[self.profil]
        # Valeurs de base propres à chaque patient
        self.base = {
            "systolique": s + rng.gauss(0, 6), "diastolique": d + rng.gauss(0, 4),
            "pouls": p + rng.gauss(0, 5), "spo2": min(99.5, o + rng.gauss(0, 0.8)),
            "temperature": t + rng.gauss(0, 0.15),
        }
        self.actuel = dict(self.base)
        self.episode = None
        self.episode_restant = 0

    def pas(self):
        # Début éventuel d'un épisode aigu (≈ 0,4 % par cycle)
        if self.episode is None and self.rng.random() < 0.004:
            self.episode = self.rng.choice(list(EPISODES))
            self.episode_restant = self.rng.randint(6, 20)

        cible = dict(self.base)
        if self.episode:
            for champ, ecart in EPISODES[self.episode].items():
                cible[champ] += ecart
            self.episode_restant -= 1
            if self.episode_restant <= 0:
                self.episode = None

        bruit = {"systolique": 2.5, "diastolique": 1.8, "pouls": 2.5, "spo2": 0.4, "temperature": 0.05}
        for champ in self.actuel:
            # Retour progressif vers la cible + bruit gaussien
            self.actuel[champ] += 0.3 * (cible[champ] - self.actuel[champ]) + self.rng.gauss(0, bruit[champ])
            bas, haut = LIMITES[champ]
            self.actuel[champ] = max(bas, min(haut, self.actuel[champ]))

        return {
            "systolique": round(self.actuel["systolique"]),
            "diastolique": round(min(self.actuel["diastolique"], self.actuel["systolique"] - 20)),
            "pouls": round(self.actuel["pouls"]),
            "spo2": round(self.actuel["spo2"]),
            "temperature": round(self.actuel["temperature"], 1),
            "horodatage": datetime.now(timezone.utc).isoformat(),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nombre", type=int, default=100)
    parser.add_argument("--intervalle", type=float, default=30.0, help="secondes entre deux cycles")
    parser.add_argument("--graine", type=int, default=None)
    parser.add_argument("--une-fois", action="store_true", help="un seul cycle puis arrêt")
    parser.add_argument("--sec", action="store_true", help="affiche sans publier (pas de MQTT)")
    args = parser.parse_args()

    rng = random.Random(args.graine)
    patients = [PatientVirtuel(f"P{i:04d}", rng) for i in range(1, args.nombre + 1)]
    repartition = {}
    for p in patients:
        repartition[p.profil] = repartition.get(p.profil, 0) + 1
    print(f"[SIM] {len(patients)} patients virtuels : {repartition}")

    client = None
    if not args.sec:
        from mqtt_commun import creer_client
        client = creer_client("simulateur-patients")

    try:
        while True:
            debut = time.time()
            for p in patients:
                mesure = p.pas()
                topic = f"hopital/patients/{p.code}/vitaux"
                if client:
                    client.publish(topic, json.dumps(mesure))
                    # étale les envois sur l'intervalle pour ne pas saturer Node-RED/Django
                    time.sleep(min(0.05, args.intervalle / max(1, len(patients)) / 2))
                else:
                    print(topic, json.dumps(mesure), f"[{p.profil}{' – ' + p.episode if p.episode else ''}]")
            print(f"[SIM] Cycle publié ({len(patients)} messages) à {datetime.now():%H:%M:%S}")
            if args.une_fois:
                break
            time.sleep(max(0, args.intervalle - (time.time() - debut)))
    except KeyboardInterrupt:
        print("\n[SIM] Arrêt.")
    finally:
        if client:
            client.loop_stop()
            client.disconnect()


if __name__ == "__main__":
    main()
