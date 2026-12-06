"""
Règles d'alerte et prédiction de tendance.

Les seuils sont des valeurs pédagogiques inspirées des repères adultes
usuels (Hypertension Canada, échelles d'alerte précoce). Ils ne remplacent
pas un protocole clinique.
"""
from datetime import timedelta

from django.utils import timezone

NIVEAUX_ORDRE = {"normal": 0, "attention": 1, "critique": 2}


def evaluer(systolique=None, diastolique=None, pouls=None, spo2=None, temperature=None):
    """Retourne la liste des anomalies : [(type, niveau, message), ...]."""
    anomalies = []

    if systolique is not None and diastolique is not None:
        if systolique >= 180 or diastolique >= 120:
            anomalies.append(("tension", "critique", f"Crise hypertensive {systolique}/{diastolique} mmHg"))
        elif systolique >= 140 or diastolique >= 90:
            anomalies.append(("tension", "attention", f"Hypertension {systolique}/{diastolique} mmHg"))
        elif systolique < 90:
            niveau = "critique" if systolique < 80 else "attention"
            anomalies.append(("tension", niveau, f"Hypotension {systolique}/{diastolique} mmHg"))

    if temperature is not None:
        t = float(temperature)
        if t >= 39.5:
            anomalies.append(("temperature", "critique", f"Forte fièvre {t:.1f} °C"))
        elif t >= 38.0:
            anomalies.append(("temperature", "attention", f"Fièvre {t:.1f} °C"))
        elif t < 35.0:
            anomalies.append(("temperature", "critique", f"Hypothermie {t:.1f} °C"))

    if spo2 is not None:
        if spo2 < 90:
            anomalies.append(("spo2", "critique", f"Désaturation SpO₂ {spo2} %"))
        elif spo2 < 94:
            anomalies.append(("spo2", "attention", f"SpO₂ basse {spo2} %"))

    if pouls is not None:
        if pouls > 130 or pouls < 40:
            anomalies.append(("pouls", "critique", f"Pouls {pouls} bpm"))
        elif pouls > 100 or pouls < 50:
            anomalies.append(("pouls", "attention", f"Pouls {pouls} bpm"))

    return anomalies


def niveau_global(anomalies):
    niveau = "normal"
    for _type, n, _msg in anomalies:
        if NIVEAUX_ORDRE[n] > NIVEAUX_ORDRE[niveau]:
            niveau = n
    return niveau


def regression_lineaire(xs, ys):
    """Moindres carrés : retourne (pente, ordonnée) ou None si impossible."""
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    pente = sxy / sxx
    return pente, my - pente * mx


def tendance(mesures, champ="systolique", horizon_min=60, fenetre_h=2, duree_min_requise=30,
             source="station"):
    """
    Régression linéaire sur les mesures récentes d'un patient et projection
    à `horizon_min` minutes. `mesures` : itérable d'objets Mesure.

    Garde-fous : une seule source (on ne mélange pas le DS18B20 et la
    simulation), au moins 5 points couvrant `duree_min_requise` minutes
    (sinon on extrapolerait une heure à partir de quelques secondes).
    """
    limite = timezone.now() - timedelta(hours=fenetre_h)
    points = [
        (m.horodatage, float(getattr(m, champ)))
        for m in mesures
        if getattr(m, champ) is not None and m.horodatage >= limite
        and (source is None or m.source == source)
    ]
    if len(points) < 5:
        return None
    t0 = min(h for h, _ in points)
    if (max(h for h, _ in points) - t0) < timedelta(minutes=duree_min_requise):
        return None
    xs = [(h - t0).total_seconds() / 60 for h, _ in points]
    ys = [v for _, v in points]
    resultat = regression_lineaire(xs, ys)
    if resultat is None:
        return None
    pente, ordonnee = resultat
    maintenant = (timezone.now() - t0).total_seconds() / 60
    prevision = ordonnee + pente * (maintenant + horizon_min)
    if abs(pente * 60) < 2:
        sens = "stable"
    elif pente > 0:
        sens = "hausse"
    else:
        sens = "baisse"
    return {
        "champ": champ,
        "pente_par_heure": round(pente * 60, 1),
        "prevision": round(prevision, 1),
        "horizon_min": horizon_min,
        "sens": sens,
        "nb_points": len(points),
    }
