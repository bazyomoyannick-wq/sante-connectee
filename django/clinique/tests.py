import json
from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from .analyse import evaluer, niveau_global, regression_lineaire, tendance
from django.contrib.auth.models import User

from .models import Alerte, CarteRFID, Hopital, Mesure, Passage, Patient, Profil

CLE = "cle-test"


def hopital_test(code="principal", cle=CLE, nom="Hôpital principal"):
    return Hopital.objects.get_or_create(code=code, defaults={"nom": nom, "cle_api": cle})[0]


def creer_patient(**champs):
    champs.setdefault("hopital", hopital_test())
    return Patient.objects.create(**champs)


def creer_personnel(identifiant, role="utilisateur", hopital=None, mdp="x"):
    user = User.objects.create_user(identifiant, password=mdp, is_staff=True)
    Profil.objects.create(utilisateur=user, hopital=hopital or hopital_test(), role=role)
    return user


class AnalyseTests(TestCase):
    def test_valeurs_normales(self):
        self.assertEqual(evaluer(120, 80, 72, 98, 36.8), [])

    def test_hypertension_et_crise(self):
        self.assertEqual(niveau_global(evaluer(150, 85)), "attention")
        self.assertEqual(niveau_global(evaluer(185, 100)), "critique")
        self.assertEqual(niveau_global(evaluer(130, 121)), "critique")

    def test_fievre_spo2_pouls(self):
        types = {t for t, _, _ in evaluer(temperature=38.4, spo2=88, pouls=135)}
        self.assertEqual(types, {"temperature", "spo2", "pouls"})
        self.assertEqual(niveau_global(evaluer(temperature=38.4)), "attention")

    def test_regression(self):
        pente, ordonnee = regression_lineaire([0, 1, 2, 3], [1, 3, 5, 7])
        self.assertAlmostEqual(pente, 2)
        self.assertAlmostEqual(ordonnee, 1)
        self.assertIsNone(regression_lineaire([1, 1], [2, 3]))


class ApiTests(TestCase):
    def setUp(self):
        self.patient = creer_patient(
            code="P0001", prenom="Léa", nom="Roy", date_naissance=date(1980, 5, 1), sexe="F",
            taille_cm=165, poids_kg=Decimal("60.0"), groupe_sanguin="O", rhesus="+",
        )
        CarteRFID.objects.create(uid="9a:3f:12:c4", patient=self.patient)
        self.client.force_login(creer_personnel("infirmier"))

    def post(self, url, data, cle=CLE):
        return self.client.post(url, json.dumps(data), content_type="application/json", HTTP_X_API_KEY=cle)

    def test_uid_normalise(self):
        self.assertTrue(CarteRFID.objects.filter(uid="9A3F12C4").exists())

    def test_imc(self):
        self.assertEqual(self.patient.imc, 22.0)
        self.assertEqual(self.patient.categorie_imc, "Poids normal")

    def test_cle_obligatoire(self):
        r = self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 120}, cle="mauvaise")
        self.assertEqual(r.status_code, 401)

    def test_mesure_normale(self):
        r = self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 118, "diastolique": 76,
                                        "pouls": 70, "spo2": 98, "temperature": 36.7})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["niveau"], "normal")
        self.assertEqual(Alerte.objects.count(), 0)

    def test_alerte_sans_repetition_et_aggravation(self):
        self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 150, "diastolique": 95})
        self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 152, "diastolique": 96})
        self.assertEqual(Alerte.objects.count(), 1)  # pas de doublon
        self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 190, "diastolique": 110})
        self.assertEqual(Alerte.objects.filter(niveau="critique").count(), 1)  # aggravation signalée

    def test_temperature_ds18b20(self):
        r = self.post("/api/mesures/", {"patient_id": "P0001", "temperature": 38.25, "source": "ds18b20"})
        self.assertEqual(r.status_code, 201)
        m = Mesure.objects.get()
        self.assertEqual(m.temperature, Decimal("38.2"))
        self.assertEqual(m.source, "ds18b20")

    def test_patient_inconnu_et_json_invalide(self):
        self.assertEqual(self.post("/api/mesures/", {"patient_id": "P9999", "systolique": 1}).status_code, 404)
        r = self.client.post("/api/mesures/", "pas du json", content_type="application/json", HTTP_X_API_KEY=CLE)
        self.assertEqual(r.status_code, 400)

    def test_scan_carte_connue(self):
        r = self.post("/api/accueil/scan/", {"uid": "9A3F12C4", "trouve": True})
        self.assertTrue(r.json()["accepte"])
        self.assertEqual(r.json()["fiche"]["patient_id"], "P0001")
        dernier = self.client.get("/api/accueil/dernier/").json()["passage"]
        self.assertEqual(dernier["fiche"]["prenom"], "Léa")

    def test_scan_carte_inconnue_journalisee(self):
        r = self.post("/api/accueil/scan/", {"uid": "DEADBEEF", "trouve": False})
        self.assertFalse(r.json()["accepte"])
        self.assertFalse(Passage.objects.get().accepte)

    def test_scan_ne_fait_pas_confiance_a_node_red(self):
        # Node-RED dit « trouvé » mais la carte n'existe pas : Django refuse.
        r = self.post("/api/accueil/scan/", {"uid": "DEADBEEF", "trouve": True})
        self.assertFalse(r.json()["accepte"])

    def test_tendance(self):
        maintenant = timezone.now()
        mesures = [
            Mesure.objects.create(patient=self.patient, systolique=120 + i * 2,
                                  horodatage=maintenant - timedelta(minutes=50 - i * 10))
            for i in range(6)
        ]
        t = tendance(mesures, "systolique")
        self.assertEqual(t["sens"], "hausse")
        self.assertAlmostEqual(t["pente_par_heure"], 12.0)

    def test_tendance_refuse_extrapolation_trop_courte(self):
        maintenant = timezone.now()
        mesures = [
            Mesure.objects.create(patient=self.patient, temperature=Decimal("37.0") - i,
                                  horodatage=maintenant - timedelta(seconds=60 - i * 10))
            for i in range(6)
        ]
        self.assertIsNone(tendance(mesures, "temperature"))

    def test_ds18b20_sonde_froide_sans_alerte_hypothermie(self):
        r = self.post("/api/mesures/", {"patient_id": "P0001", "temperature": 34.2, "source": "ds18b20"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Alerte.objects.count(), 0)

    def test_pages(self):
        self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 185, "diastolique": 100})
        for url in ("/", "/accueil/", "/patients/P0001/", "/alertes/", "/passages/",
                    "/api/patients/P0001/", "/api/patients/P0001/historique/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertContains(self.client.get("/?filtre=critique"), "P0001")

    def test_acquitter(self):
        self.post("/api/mesures/", {"patient_id": "P0001", "systolique": 185, "diastolique": 100})
        a = Alerte.objects.get()
        self.client.post(f"/alertes/{a.pk}/acquitter/")
        a.refresh_from_db()
        self.assertTrue(a.acquittee)


class StationTriageTests(TestCase):
    def setUp(self):
        self.patient = creer_patient(
            code="P0002", prenom="Karim", nom="Benali", date_naissance=date(1990, 1, 1), sexe="M",
            taille_cm=170, poids_kg=Decimal("70.0"), groupe_sanguin="A", rhesus="+",
        )
        CarteRFID.objects.create(uid="04A1B2C3", patient=self.patient)
        self.client.force_login(creer_personnel("infirmier"))

    def post(self, data):
        return self.client.post("/api/mesures/", json.dumps(data), content_type="application/json",
                                HTTP_X_API_KEY=CLE)

    def test_mesure_par_uid_met_a_jour_poids_taille_imc(self):
        r = self.post({"uid": "04:a1:b2:c3", "poids_kg": 81.04, "taille_cm": 180.4,
                       "temperature": 36.7, "source": "station"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["patient_id"], "P0002")
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.poids_kg, Decimal("81.0"))
        self.assertEqual(self.patient.taille_cm, 180)
        self.assertEqual(r.json()["imc"], 25.0)
        m = Mesure.objects.get()
        self.assertEqual((m.poids_kg, m.taille_cm, m.source), (Decimal("81.0"), 180, "station"))

    def test_carte_inconnue_404(self):
        self.assertEqual(self.post({"uid": "DEADBEEF", "poids_kg": 70}).status_code, 404)

    def test_valeurs_invraisemblables_refusees(self):
        self.assertEqual(self.post({"uid": "04A1B2C3", "poids_kg": 0.4}).status_code, 400)
        self.assertEqual(self.post({"uid": "04A1B2C3", "taille_cm": 20}).status_code, 400)
        self.assertEqual(self.post({"uid": "04A1B2C3", "temperature": 85}).status_code, 400)
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.poids_kg, Decimal("70.0"))

    def test_fiche_accueil_montre_mesure_station(self):
        self.post({"uid": "04A1B2C3", "poids_kg": 75, "taille_cm": 172, "temperature": 36.9})
        self.client.post("/api/accueil/scan/", json.dumps({"uid": "04A1B2C3"}),
                         content_type="application/json", HTTP_X_API_KEY=CLE)
        fiche = self.client.get("/api/accueil/dernier/").json()["passage"]["fiche"]
        self.assertEqual(fiche["derniere_mesure"]["poids_kg"], 75.0)
        self.assertEqual(fiche["poids_kg"], 75.0)

    def test_derniere_temperature_valide_conservee(self):
        self.post({"uid": "04A1B2C3", "poids_kg": 75, "temperature": 37.1})
        self.post({"uid": "04A1B2C3", "poids_kg": 75.2})          # pesée sans température
        r = self.client.get("/api/patients/P0002/").json()
        self.assertEqual(r["derniere_mesure"]["temperature"], 37.1)
        self.assertEqual(r["derniere_mesure"]["poids_kg"], 75.2)
        self.assertContains(self.client.get("/"), "37,1 °C")

    def test_purge_simulation(self):
        Mesure.objects.create(patient=self.patient, systolique=190, diastolique=100, source="simulation")
        m = Mesure.objects.filter(source="simulation").first()
        Alerte.objects.create(patient=self.patient, mesure=m, type="tension", niveau="critique", message="x")
        self.post({"uid": "04A1B2C3", "poids_kg": 75})
        call_command("purger_mesures", "--simulation", verbosity=0)
        self.assertEqual(list(Mesure.objects.values_list("source", flat=True)), ["station"])
        self.assertEqual(Alerte.objects.count(), 0)


class CommandesTests(TestCase):
    def test_peupler_et_associer(self):
        call_command("peupler", verbosity=0)
        self.assertEqual(Patient.objects.count(), 100)
        self.assertEqual(CarteRFID.objects.count(), 100)
        call_command("associer_carte", "aa bb cc dd", "P0007", verbosity=0)
        self.assertEqual(CarteRFID.objects.get(uid="AABBCCDD").patient.code, "P0007")


class EspacePatientTests(TestCase):
    def setUp(self):
        self.a = creer_patient(
            code="P0010", prenom="Alice", nom="Arsenault", date_naissance=date(1990, 1, 1), sexe="F",
            taille_cm=165, poids_kg=Decimal("60.0"), groupe_sanguin="A", rhesus="+",
        )
        self.b = creer_patient(
            code="P0011", prenom="Bruno", nom="Boudreau", date_naissance=date(1985, 1, 1), sexe="M",
            taille_cm=180, poids_kg=Decimal("95.0"), groupe_sanguin="O", rhesus="-",
        )
        Mesure.objects.create(patient=self.a, poids_kg=Decimal("60.0"), temperature=Decimal("36.7"), validee=True)
        Mesure.objects.create(patient=self.b, poids_kg=Decimal("95.0"), temperature=Decimal("39.1"), validee=True)
        Mesure.objects.create(patient=self.a, temperature=Decimal("38.0"))       # pas encore validée
        Alerte.objects.create(patient=self.b, type="temperature", niveau="attention", message="Fièvre 39.1 °C")
        call_command("creer_compte_patient", "P0010", "alice", "--mdp", "AliceSante2026", verbosity=0)
        call_command("creer_compte_patient", "P0011", "bruno", "--mdp", "BrunoSante2026", verbosity=0)
        self.staff = creer_personnel("infirmiere")

    def test_connexion_obligatoire(self):
        r = self.client.get("/mon-dossier/")
        self.assertRedirects(r, "/mon-dossier/connexion/?next=/mon-dossier/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/mon-dossier/historique/").status_code, 302)

    def test_chaque_patient_ne_voit_que_son_dossier(self):
        self.client.login(username="alice", password="AliceSante2026")
        page = self.client.get("/mon-dossier/").content.decode()
        self.assertIn("Bonjour Alice", page)
        self.assertNotIn("Bruno", page)
        self.assertNotIn("39.1", page)
        histo = self.client.get("/mon-dossier/historique/").json()
        self.assertEqual([p["v"] for p in histo["temperature"]], [36.7])

    def test_etat_et_alertes(self):
        self.client.login(username="bruno", password="BrunoSante2026")
        r = self.client.get("/mon-dossier/")
        self.assertEqual(r.context["etat"], "orange")
        self.assertContains(r, "Fièvre 39.1 °C")
        self.assertEqual(r.context["couleur_imc"], "orange")   # IMC 29.3

    def test_compte_sans_dossier_refuse(self):
        self.client.login(username="infirmiere", password="x")
        self.assertEqual(self.client.get("/mon-dossier/").status_code, 403)

    def test_connexion_par_formulaire_et_deconnexion(self):
        r = self.client.post("/mon-dossier/connexion/", {"username": "alice", "password": "AliceSante2026"})
        self.assertRedirects(r, "/mon-dossier/", fetch_redirect_response=False)
        mauvais = self.client.post("/mon-dossier/connexion/", {"username": "alice", "password": "faux"})
        self.assertEqual(mauvais.status_code, 302)  # déjà connectée : redirigée
        self.client.post("/mon-dossier/deconnexion/")
        self.assertEqual(self.client.get("/mon-dossier/").status_code, 302)

    def test_mauvais_mot_de_passe(self):
        r = self.client.post("/mon-dossier/connexion/", {"username": "alice", "password": "faux"})
        self.assertContains(r, "incorrect")

    def test_commande_reinitialise_et_refuse_doublon(self):
        from django.core.management.base import CommandError
        call_command("creer_compte_patient", "P0010", "alice", "--mdp", "Nouveau2026", verbosity=0)
        self.assertTrue(self.client.login(username="alice", password="Nouveau2026"))
        with self.assertRaises(CommandError):
            call_command("creer_compte_patient", "P0011", "alice", verbosity=0)
        with self.assertRaises(CommandError):
            call_command("creer_compte_patient", "P0011", "infirmiere", verbosity=0)

    def test_pwa(self):
        m = self.client.get("/mon-dossier/manifest.webmanifest")
        self.assertEqual(m.json()["start_url"], "/mon-dossier/")
        self.assertEqual(m.json()["display"], "standalone")
        sw = self.client.get("/mon-dossier/sw.js")
        self.assertEqual(sw["Content-Type"], "application/javascript")
        self.assertEqual(sw["Service-Worker-Allowed"], "/mon-dossier/")


class ApiStationTests(TestCase):
    def setUp(self):
        self.p = creer_patient(
            code="P0020", prenom="Romuald", nom="Dovoeho", date_naissance=date(2000, 1, 1), sexe="M",
            taille_cm=160, poids_kg=Decimal("60.0"), groupe_sanguin="A", rhesus="-",
        )
        CarteRFID.objects.create(uid="CC54E938", patient=self.p)

    def post(self, url, data, cle=CLE):
        return self.client.post(url, json.dumps(data), content_type="application/json", HTTP_X_API_KEY=cle)

    def get(self, url):
        return self.client.get(url, HTTP_X_API_KEY=CLE)

    def test_sans_badge_refuse(self):
        r = self.post("/api/station/mesure/", {"capteur": "poids", "poids_kg": 70})
        self.assertEqual(r.status_code, 409)

    def test_cle_obligatoire(self):
        self.assertEqual(self.post("/api/station/mesure/", {"capteur": "poids", "poids_kg": 70}, cle="x").status_code, 401)
        self.assertEqual(self.client.get("/api/station/resultat/").status_code, 401)

    def test_parcours_complet_par_api(self):
        r = self.post("/api/accueil/scan/", {"uid": "CC54E938"})
        self.assertTrue(r.json()["accepte"])
        self.assertEqual(self.get("/api/station/patient/").json()["patient_id"], "P0020")

        self.assertEqual(self.post("/api/station/mesure/", {"capteur": "temperature", "temperature": 36.9}).status_code, 201)
        self.post("/api/station/mesure/", {"capteur": "poids", "poids_kg": 72.4})
        res = self.get("/api/station/resultat/").json()
        self.assertFalse(res["complet"])                    # taille pas encore mesurée
        self.post("/api/station/mesure/", {"capteur": "taille", "taille_cm": 172})
        res = self.get("/api/station/resultat/").json()
        self.assertTrue(res["complet"])
        self.assertEqual((res["poids_kg"], res["taille_cm"], res["imc"]), (72.4, 172, 24.5))
        self.assertEqual(Mesure.objects.filter(patient=self.p).count(), 3)

    def test_carte_refusee_annule_le_patient(self):
        self.post("/api/accueil/scan/", {"uid": "CC54E938"})
        self.post("/api/accueil/scan/", {"uid": "DEADBEEF"})
        self.assertEqual(self.post("/api/station/mesure/", {"capteur": "poids", "poids_kg": 70}).status_code, 409)

    def test_capteur_inconnu(self):
        self.post("/api/accueil/scan/", {"uid": "CC54E938"})
        self.assertEqual(self.post("/api/station/mesure/", {"capteur": "pouls", "pouls": 70}).status_code, 400)
        self.assertEqual(self.post("/api/station/mesure/", {"capteur": "poids", "poids_kg": 0.3}).status_code, 400)


class ReglesServeurTests(TestCase):
    """Règles du projet microcontrôleur/serveur : comptes, rôles, historique, validation, codes HTTP."""

    def setUp(self):
        self.patient = creer_patient(
            code="P0030", prenom="Dicko", nom="Keita", date_naissance=date(1995, 1, 1), sexe="M",
            taille_cm=175, poids_kg=Decimal("70.0"), groupe_sanguin="B", rhesus="+",
        )
        self.mesure = Mesure.objects.create(patient=self.patient, temperature=Decimal("36.8"), source="station")
        call_command("creer_compte_personnel", "infirmiere", "--mdp", "Infirmiere2026", verbosity=0)
        call_command("creer_compte_personnel", "chef", "--mdp", "Admin20266", "--admin", verbosity=0)
        call_command("creer_compte_patient", "P0030", "dicko", "--mdp", "Dicko2026", verbosity=0)

    def test_pages_exigent_connexion(self):
        for url in ("/", "/accueil/", "/alertes/", "/passages/", "/patients/P0030/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith("/connexion/"))
        self.assertEqual(self.client.get("/api/accueil/dernier/").status_code, 401)
        self.assertEqual(self.client.get("/api/patients/P0030/").status_code, 401)

    def test_compte_patient_refuse_aux_pages_du_personnel(self):
        r = self.client.post("/connexion/", {"username": "dicko", "password": "Dicko2026"})
        self.assertContains(r, "pas accès aux pages du personnel")
        self.client.login(username="dicko", password="Dicko2026")
        self.assertEqual(self.client.get("/").status_code, 403)
        self.assertEqual(self.client.get("/api/patients/P0030/").status_code, 403)

    def test_utilisateur_consulte_mais_ne_supprime_pas(self):
        self.client.login(username="infirmiere", password="Infirmiere2026")
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertNotContains(self.client.get("/patients/P0030/"), "Supprimer")
        r = self.client.post(f"/mesures/{self.mesure.pk}/supprimer/")
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Mesure.objects.filter(pk=self.mesure.pk).exists())
        self.assertEqual(self.client.get("/suppressions/").status_code, 403)

    def test_admin_supprime_et_historique(self):
        from .models import Suppression
        self.client.login(username="chef", password="Admin20266")
        r = self.client.post(f"/mesures/{self.mesure.pk}/supprimer/", follow=True)
        self.assertContains(r, "Supprimée")
        s = Suppression.objects.get()
        self.assertEqual((s.utilisateur, s.type_objet), ("chef", "mesure"))
        self.assertEqual(s.donnees["temperature"], "36.8")
        self.assertContains(self.client.get("/suppressions/"), "P0030")

    def test_suppression_par_admin_django_journalisee(self):
        from .models import Suppression
        self.client.login(username="chef", password="Admin20266")
        self.client.post(f"/admin/clinique/mesure/{self.mesure.pk}/delete/", {"post": "yes"})
        self.assertEqual(Suppression.objects.get().utilisateur, "chef")

    def test_saisie_manuelle_valide_et_invalide(self):
        self.client.login(username="infirmiere", password="Infirmiere2026")
        r = self.client.post("/patients/P0030/mesure/", {"temperature": "38,6"}, follow=True)
        self.assertContains(r, "Mesure enregistrée")
        self.assertContains(r, "Fièvre")
        r = self.client.post("/patients/P0030/mesure/", {"temperature": "60"}, follow=True)
        self.assertContains(r, "Mesure refusée (400)")
        r = self.client.post("/patients/P0030/mesure/", {"systolique": "80", "diastolique": "120"}, follow=True)
        self.assertContains(r, "supérieure à la diastolique")
        r = self.client.post("/patients/P0030/mesure/", {"systolique": "120"}, follow=True)
        self.assertContains(r, "les deux valeurs")
        self.assertEqual(Mesure.objects.filter(source="manuel").count(), 1)

    def test_codes_http_api(self):
        self.assertEqual(self.client.get("/api/station/mesure/", HTTP_X_API_KEY=CLE).status_code, 405)
        self.assertEqual(self.client.post("/api/station/mesure/", "pas du json",
                                          content_type="application/json", HTTP_X_API_KEY=CLE).status_code, 400)

    def test_acquitter_donne_un_retour(self):
        a = Alerte.objects.create(patient=self.patient, type="temperature", niveau="attention", message="Fièvre 38.4 °C")
        self.client.login(username="infirmiere", password="Infirmiere2026")
        r = self.client.post(f"/alertes/{a.pk}/acquitter/", follow=True)
        self.assertContains(r, "Alerte acquittée")


class MultiHopitauxTests(TestCase):
    """Deux hôpitaux utilisent la plateforme en même temps, chacun avec ses comptes, patients et ESP32."""

    def setUp(self):
        self.nord = hopital_test("chu-nord", "cle-nord", "CHU Nord")
        self.sud = hopital_test("clinique-sud", "cle-sud", "Clinique Sud")
        self.sud.couleur = "#8a1c2b"
        self.sud.save()
        champs = dict(date_naissance=date(1990, 1, 1), sexe="F", taille_cm=170, poids_kg=Decimal("65.0"),
                      groupe_sanguin="A", rhesus="+")
        # Le même Patient_ID existe dans les deux hôpitaux
        self.pn = creer_patient(hopital=self.nord, code="P0001", prenom="Nora", nom="Nordin", **champs)
        self.ps = creer_patient(hopital=self.sud, code="P0001", prenom="Sami", nom="Sudre", **champs)
        CarteRFID.objects.create(uid="AAAA0001", patient=self.pn)
        CarteRFID.objects.create(uid="BBBB0001", patient=self.ps)
        self.inf_nord = creer_personnel("inf.nord", hopital=self.nord, mdp="NordNord2026")
        self.admin_nord = creer_personnel("admin.nord", "admin", hopital=self.nord, mdp="NordAdmin2026")
        self.admin_sud = creer_personnel("admin.sud", "admin", hopital=self.sud, mdp="SudAdmin2026")
        Alerte.objects.create(patient=self.ps, type="temperature", niveau="attention", message="Fièvre Sud")

    def api(self, methode, url, cle, data=None):
        if methode == "get":
            return self.client.get(url, HTTP_X_API_KEY=cle)
        return self.client.post(url, json.dumps(data), content_type="application/json", HTTP_X_API_KEY=cle)

    def test_chaque_personnel_ne_voit_que_son_hopital(self):
        self.client.force_login(self.inf_nord)
        page = self.client.get("/").content.decode()
        self.assertIn("Nordin", page)
        self.assertNotIn("Sudre", page)
        self.assertContains(self.client.get("/patients/P0001/"), "Nora")
        self.assertNotContains(self.client.get("/alertes/"), "Fièvre Sud")
        alerte_sud = Alerte.objects.get(message="Fièvre Sud")
        self.assertEqual(self.client.post(f"/alertes/{alerte_sud.pk}/acquitter/").status_code, 404)
        self.assertEqual(self.client.get("/api/patients/P0001/").json()["prenom"], "Nora")

    def test_cle_api_designe_l_hopital(self):
        r = self.api("post", "/api/accueil/scan/", "cle-sud", {"uid": "AAAA0001"})
        self.assertFalse(r.json()["accepte"])                     # carte du Nord refusée au Sud
        self.assertTrue(self.api("post", "/api/accueil/scan/", "cle-nord", {"uid": "AAAA0001"}).json()["accepte"])
        self.assertEqual(self.api("post", "/api/accueil/scan/", "inconnue", {"uid": "AAAA0001"}).status_code, 401)

    def test_deux_stations_en_meme_temps(self):
        self.api("post", "/api/accueil/scan/", "cle-nord", {"uid": "AAAA0001"})
        self.api("post", "/api/accueil/scan/", "cle-sud", {"uid": "BBBB0001"})
        self.assertEqual(self.api("post", "/api/station/mesure/", "cle-nord",
                                  {"capteur": "poids", "poids_kg": 61.5}).status_code, 201)
        self.assertEqual(self.api("post", "/api/station/mesure/", "cle-sud",
                                  {"capteur": "poids", "poids_kg": 88.0}).status_code, 201)
        self.pn.refresh_from_db()
        self.ps.refresh_from_db()
        self.assertEqual((self.pn.poids_kg, self.ps.poids_kg), (Decimal("61.5"), Decimal("88.0")))
        self.assertEqual(self.api("get", "/api/station/patient/", "cle-sud").json()["prenom"], "Sami")
        # La page Accueil de chaque hôpital montre SON dernier badge
        self.client.force_login(self.inf_nord)
        self.assertEqual(self.client.get("/api/accueil/dernier/").json()["passage"]["uid"], "AAAA0001")

    def test_badge_d_un_hopital_ne_sert_pas_a_l_autre(self):
        self.api("post", "/api/accueil/scan/", "cle-nord", {"uid": "AAAA0001"})
        self.assertEqual(self.api("post", "/api/station/mesure/", "cle-sud",
                                  {"capteur": "temperature", "temperature": 36.9}).status_code, 409)

    def test_interface_propre_a_chaque_hopital(self):
        self.client.force_login(self.admin_sud)
        page = self.client.get("/").content.decode()
        self.assertIn("Clinique Sud", page)
        self.assertIn("--accent: #8a1c2b", page)
        self.assertIn("admin.sud · administrateur", page)
        self.assertNotIn("CHU Nord", page)
        self.client.logout()
        self.assertContains(self.client.get("/connexion/?h=chu-nord"), "CHU Nord")
        self.assertContains(self.client.get("/mon-dossier/connexion/?h=clinique-sud"), "Clinique Sud")

    def test_mon_dossier_aux_couleurs_de_l_hopital(self):
        call_command("creer_compte_patient", "P0001", "sami", "--mdp", "SamiSud2026",
                     "--hopital", "clinique-sud", verbosity=0)
        self.client.login(username="sami", password="SamiSud2026")
        r = self.client.get("/mon-dossier/")
        self.assertContains(r, "Bonjour Sami")
        self.assertContains(r, "Clinique Sud")
        self.assertEqual(self.client.get("/mon-dossier/manifest.webmanifest").json()["theme_color"], "#8a1c2b")

    def test_admin_django_limite_a_son_hopital(self):
        self.client.force_login(self.admin_nord)
        liste = self.client.get("/admin/clinique/patient/").content.decode()
        self.assertIn("Nordin", liste)
        self.assertNotIn("Sudre", liste)
        self.assertEqual(self.client.get(f"/admin/clinique/patient/{self.ps.pk}/change/").status_code, 302)
        comptes = self.client.get("/admin/auth/user/").content.decode()
        self.assertIn("inf.nord", comptes)
        self.assertNotIn("admin.sud", comptes)
        self.assertEqual(self.client.get(f"/admin/auth/user/{self.admin_sud.pk}/password/").status_code, 404)
        self.assertContains(self.client.get("/admin/"), "CHU Nord – administration")

    def test_admin_cree_compte_et_patient_dans_son_hopital(self):
        self.client.force_login(self.admin_nord)
        r = self.client.post("/admin/auth/user/add/", {
            "username": "aide.nord", "password1": "Tr3s-Solide-2026", "password2": "Tr3s-Solide-2026",
            "profil-TOTAL_FORMS": "1", "profil-INITIAL_FORMS": "0",
            "profil-MIN_NUM_FORMS": "1", "profil-MAX_NUM_FORMS": "1", "profil-0-role": "utilisateur",
        })
        self.assertEqual(r.status_code, 302, r.context and [r.context["adminform"].form.errors, [f.errors for f in r.context["inline_admin_formsets"][0].formset.forms] if r.context.get("inline_admin_formsets") else None])
        aide = User.objects.get(username="aide.nord")
        self.assertEqual((aide.profil.hopital, aide.profil.role, aide.is_staff, aide.is_superuser),
                         (self.nord, "utilisateur", True, False))
        donnees = {"code": "p0001", "prenom": "X", "nom": "Y", "date_naissance": "1990-01-01", "sexe": "M",
                   "taille_cm": "170", "poids_kg": "70", "groupe_sanguin": "O", "rhesus": "+",
                   "cartes-TOTAL_FORMS": "0", "cartes-INITIAL_FORMS": "0"}
        r = self.client.post("/admin/clinique/patient/add/", donnees)
        self.assertContains(r, "existe déjà dans votre hôpital")       # P0001 existe déjà au Nord
        donnees["code"] = "P0002"
        self.assertEqual(self.client.post("/admin/clinique/patient/add/", donnees).status_code, 302)
        self.assertEqual(Patient.objects.get(code="P0002").hopital, self.nord)

    def test_utilisateur_et_patient_n_entrent_pas_dans_admin(self):
        self.client.force_login(self.inf_nord)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.assertEqual(self.client.get("/suppressions/").status_code, 403)

    def test_historique_des_suppressions_par_hopital(self):
        m = Mesure.objects.create(patient=self.ps, temperature=Decimal("37.0"))
        self.client.force_login(self.admin_nord)
        self.assertEqual(self.client.post(f"/mesures/{m.pk}/supprimer/").status_code, 404)   # pas son patient
        self.client.force_login(self.admin_sud)
        self.client.post(f"/mesures/{m.pk}/supprimer/")
        self.assertContains(self.client.get("/suppressions/"), "P0001")
        self.client.force_login(self.admin_nord)
        self.assertNotContains(self.client.get("/suppressions/"), "admin.sud")

    def test_commandes(self):
        from io import StringIO

        from django.core.management.base import CommandError
        sortie = StringIO()
        call_command("creer_hopital", "Hôpital Est", "hopital-est", "--couleur", "#225588",
                     "--admin", "admin.est", "--mdp", "EstAdmin2026", stdout=sortie)
        est = Hopital.objects.get(code="hopital-est")
        self.assertIn(est.cle_api, sortie.getvalue())
        self.assertEqual(User.objects.get(username="admin.est").profil.role, "admin")
        with self.assertRaises(CommandError):        # plusieurs hôpitaux : --hopital obligatoire
            call_command("creer_compte_personnel", "x.y", "--mdp", "XyXy2026", verbosity=0)
        with self.assertRaises(CommandError):        # un compte ne change pas d'hôpital
            call_command("creer_compte_personnel", "inf.nord", "--mdp", "XyXy2026",
                         "--hopital", "clinique-sud", verbosity=0)
        call_command("peupler", "--hopital", "hopital-est", "--nombre", "5", verbosity=0)
        self.assertEqual(est.patients.count(), 5)
        call_command("associer_carte", "CAFE0001", "P0001", "--hopital", "hopital-est", verbosity=0)
        self.assertEqual(CarteRFID.objects.get(uid="CAFE0001").patient.hopital, est)

    def test_carte_d_un_autre_hopital_non_reassignable(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("associer_carte", "AAAA0001", "P0001", "--hopital", "clinique-sud", verbosity=0)
        self.assertEqual(CarteRFID.objects.get(uid="AAAA0001").patient, self.pn)

    def test_connexion_sans_next_va_au_tableau_de_bord(self):
        r = self.client.post("/connexion/", {"username": "admin.nord", "password": "NordAdmin2026", "next": ""})
        self.assertRedirects(r, "/", fetch_redirect_response=False)


class AppareilsTests(TestCase):
    """Relier un équipement acheté à son hôpital, puis l'utiliser avec sa propre clé."""

    def setUp(self):
        from .models import Appareil
        self.sud = hopital_test("clinique-sud", "cle-sud", "Clinique Sud")
        self.nord = hopital_test("chu-nord", "cle-nord", "CHU Nord")
        self.p = creer_patient(hopital=self.sud, code="P0001", prenom="Sami", nom="Sudre",
                               date_naissance=date(1990, 1, 1), sexe="M", taille_cm=170,
                               poids_kg=Decimal("70.0"), groupe_sanguin="A", rhesus="+")
        CarteRFID.objects.create(uid="BBBB0001", patient=self.p)
        self.admin_sud = creer_personnel("admin.sud", "admin", hopital=self.sud)
        self.client.force_login(self.admin_sud)
        self.client.post("/admin/clinique/appareil/add/", {"nom": "Balance triage", "type": "balance", "actif": "on"})
        self.balance = Appareil.objects.get()
        self.client.logout()

    def activer(self, **donnees):
        return self.client.post("/api/appareils/activer/", json.dumps(donnees), content_type="application/json")

    def test_ajout_dans_admin_cree_un_code(self):
        self.assertEqual(self.balance.hopital, self.sud)
        self.assertEqual(len(self.balance.code_activation), 8)
        self.assertEqual(self.balance.etat, "en attente d'activation")
        self.client.force_login(self.admin_sud)
        self.assertContains(self.client.get(f"/admin/clinique/appareil/{self.balance.pk}/change/"),
                            self.balance.code_activation[:4])

    def test_activation_puis_mesure_avec_la_cle_de_l_appareil(self):
        code = self.balance.code_activation
        r = self.activer(code=f"{code[:4].lower()}-{code[4:]}", mac="24:6F:28:AA:BB:CC", type="balance")
        self.assertEqual(r.status_code, 201)
        cle = r.json()["cle"]
        self.assertEqual(r.json()["hopital"], "Clinique Sud")
        self.assertEqual(self.activer(code=code, type="balance").status_code, 404)      # usage unique
        self.assertEqual(self.client.get("/api/appareils/moi/", HTTP_X_API_KEY=cle).json()["appareil"], "Balance triage")
        # La clé de l'appareil vaut pour SON hôpital
        self.client.post("/api/accueil/scan/", json.dumps({"uid": "BBBB0001"}),
                         content_type="application/json", HTTP_X_API_KEY="cle-sud")
        r = self.client.post("/api/station/mesure/", json.dumps({"capteur": "poids", "poids_kg": 71.2}),
                             content_type="application/json", HTTP_X_API_KEY=cle)
        self.assertEqual(r.status_code, 201)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.mac, "24:6F:28:AA:BB:CC")
        self.assertIsNotNone(self.balance.derniere_connexion)

    def test_codes_http_activation(self):
        self.assertEqual(self.client.post("/api/appareils/activer/", "x", content_type="application/json").status_code, 400)
        self.assertEqual(self.activer(code="").status_code, 400)
        self.assertEqual(self.activer(code="ZZZZZZZZ").status_code, 404)
        self.assertEqual(self.activer(code=self.balance.code_activation, type="rfid").status_code, 409)
        self.assertEqual(self.client.get("/api/appareils/activer/").status_code, 405)

    def test_code_expire(self):
        from datetime import timedelta
        self.balance.code_cree_le = timezone.now() - timedelta(days=8)
        self.balance.save()
        self.assertEqual(self.activer(code=self.balance.code_activation).status_code, 404)

    def test_desactiver_ou_reappairer_coupe_l_ancienne_cle(self):
        cle = self.activer(code=self.balance.code_activation).json()["cle"]
        self.balance.refresh_from_db()
        self.balance.actif = False
        self.balance.save()
        self.assertEqual(self.client.get("/api/appareils/moi/", HTTP_X_API_KEY=cle).status_code, 401)
        self.balance.actif = True
        self.balance.save()
        self.client.force_login(self.admin_sud)
        self.client.post("/admin/clinique/appareil/", {"action": "generer_nouveau_code",
                                                       "_selected_action": [self.balance.pk]})
        self.client.logout()
        self.assertEqual(self.client.get("/api/appareils/moi/", HTTP_X_API_KEY=cle).status_code, 401)
        self.balance.refresh_from_db()
        self.assertTrue(self.balance.code_valide)

    def test_appareils_d_un_autre_hopital_invisibles(self):
        admin_nord = creer_personnel("admin.nord", "admin", hopital=self.nord)
        self.client.force_login(admin_nord)
        self.assertNotContains(self.client.get("/admin/clinique/appareil/"), "Balance triage")



class Niveau1Tests(TestCase):
    """Journal des accès, verrouillage, inactivité, gestion par le personnel, validation, sauvegarde."""

    def setUp(self):
        self.h = hopital_test()
        self.autre = hopital_test("sud", "cle-sud", "Clinique Sud")
        from .models import Docteur
        self.doc = Docteur.objects.create(hopital=self.h, prenom="Ana", nom="Martin")
        self.doc_sud = Docteur.objects.create(hopital=self.autre, prenom="Sud", nom="Doc")
        self.p = creer_patient(code="P0007", prenom="Élise", nom="Côté", date_naissance=date(1990, 1, 1), sexe="F",
                               taille_cm=165, poids_kg=Decimal("60.0"), groupe_sanguin="A", rhesus="+")
        CarteRFID.objects.create(uid="CAFE0007", patient=self.p)
        self.inf = creer_personnel("infirmiere", mdp="Infirmiere2026")
        self.chef = creer_personnel("chef", "admin", mdp="Admin2026x")

    # ---- journal des accès
    def test_ouvrir_une_fiche_est_journalise(self):
        from .models import AccesDossier
        self.client.force_login(self.inf)
        self.client.get("/patients/P0007/")
        self.client.get("/patients/P0007/")           # même minute : une seule ligne
        a = AccesDossier.objects.get()
        self.assertEqual((a.utilisateur, a.action, a.patient_code, a.hopital), ("infirmiere", "fiche", "P0007", self.h))
        self.client.force_login(self.chef)
        self.assertContains(self.client.get("/acces/?patient=P0007"), "infirmiere")
        self.client.force_login(self.inf)
        self.assertEqual(self.client.get("/acces/").status_code, 403)     # réservé à l'administrateur

    def test_badge_a_l_accueil_journalise_une_fois(self):
        from .models import AccesDossier
        self.client.post("/api/accueil/scan/", json.dumps({"uid": "CAFE0007"}),
                         content_type="application/json", HTTP_X_API_KEY=CLE)
        self.client.force_login(self.inf)
        for _ in range(3):
            self.client.get("/api/accueil/dernier/")
        self.assertEqual(AccesDossier.objects.filter(action="accueil").count(), 1)

    # ---- verrouillage
    def test_cinq_echecs_bloquent_le_compte(self):
        for i in range(4):
            r = self.client.post("/connexion/", {"username": "infirmiere", "password": "faux"})
        self.assertContains(r, "Encore 1 essai")
        r = self.client.post("/connexion/", {"username": "infirmiere", "password": "faux"})
        self.assertContains(r, "bloqué jusqu")
        r = self.client.post("/connexion/", {"username": "infirmiere", "password": "Infirmiere2026"})
        self.assertContains(r, "bloqué jusqu")                       # même le bon mot de passe est refusé
        self.assertFalse(self.client.login(username="infirmiere", password="Infirmiere2026"))
        # l'administrateur débloque le compte dans /admin/
        self.client.force_login(self.chef)
        self.client.post("/admin/auth/user/", {"action": "debloquer", "_selected_action": [self.inf.pk]})
        self.client.logout()
        self.assertTrue(self.client.login(username="infirmiere", password="Infirmiere2026"))

    def test_un_succes_remet_le_compteur_a_zero(self):
        from .models import VerrouConnexion
        for _ in range(3):
            self.client.post("/connexion/", {"username": "infirmiere", "password": "faux"})
        self.client.post("/connexion/", {"username": "infirmiere", "password": "Infirmiere2026"})
        self.assertFalse(VerrouConnexion.objects.exists())

    # ---- inactivité
    def test_deconnexion_apres_inactivite(self):
        import time
        self.client.force_login(self.inf)
        self.assertEqual(self.client.get("/").status_code, 200)
        s = self.client.session
        s["derniere_activite"] = time.time() - 16 * 60
        s.save()
        r = self.client.get("/patients/P0007/")
        self.assertTrue(r["Location"].startswith("/connexion/?expiree=1"))
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_rafraichissement_automatique_ne_prolonge_pas(self):
        import time
        self.client.force_login(self.inf)
        self.client.get("/")
        s = self.client.session
        s["derniere_activite"] = time.time() - 10 * 60
        s.save()
        self.client.get("/api/accueil/dernier/")
        self.client.get("/?auto=1")
        self.assertLess(self.client.session["derniere_activite"], time.time() - 9 * 60)
        s = self.client.session
        s["derniere_activite"] = time.time() - 16 * 60
        s.save()
        self.assertEqual(self.client.get("/api/accueil/dernier/").status_code, 401)

    # ---- nouveau patient, carte, accès Mon dossier
    def test_infirmiere_cree_un_patient_avec_sa_carte(self):
        self.client.force_login(self.inf)
        donnees = {"prenom": "Noé", "nom": "Léger", "date_naissance": "2001-04-03", "sexe": "M", "taille_cm": "178",
                   "poids_kg": "74.5", "groupe_sanguin": "O", "rhesus": "+", "medecin": self.doc.pk,
                   "uid_carte": "ab:cd:ef:01"}
        r = self.client.post("/patients/nouveau/", donnees)
        self.assertRedirects(r, "/patients/P0008/", fetch_redirect_response=False)
        nouveau = Patient.objects.get(code="P0008")
        self.assertEqual((nouveau.hopital, nouveau.cartes.get().uid), (self.h, "ABCDEF01"))
        # carte déjà prise, taille impossible, médecin d'un autre hôpital : refusés
        donnees.update(uid_carte="CAFE0007", taille_cm="20", medecin=self.doc_sud.pk)
        r = self.client.post("/patients/nouveau/", donnees)
        self.assertContains(r, "déjà attribuée")
        self.assertContains(r, "entre 40 et 250")
        self.assertEqual(Patient.objects.filter(hopital=self.h).count(), 2)

    def test_acces_mon_dossier_cree_puis_reinitialise(self):
        import re
        self.client.force_login(self.inf)
        r = self.client.post("/patients/P0007/acces-mon-dossier/", follow=True)
        texte = r.content.decode()
        ident, mdp = re.search(r"identifiant « ([^»]+) », mot de passe « ([^»]+) »", texte).groups()
        self.assertEqual(ident, "elise.cote")
        self.client.logout()
        self.assertTrue(self.client.login(username=ident, password=mdp))
        self.assertEqual(self.client.get("/mon-dossier/").status_code, 200)
        self.client.force_login(self.inf)
        r = self.client.post("/patients/P0007/acces-mon-dossier/", follow=True)
        mdp2 = re.search(r"mot de passe « ([^»]+) »", r.content.decode()).group(1)
        self.client.logout()
        self.assertFalse(self.client.login(username=ident, password=mdp))
        self.assertTrue(self.client.login(username=ident, password=mdp2))

    def test_ajouter_carte(self):
        self.client.force_login(self.inf)
        self.client.post("/patients/P0007/carte/", {"uid": "11223344"})
        self.assertEqual(self.p.cartes.count(), 2)
        r = self.client.post("/patients/P0007/carte/", {"uid": "CAFE0007"}, follow=True)
        self.assertContains(r, "déjà attribuée")

    # ---- rendez-vous
    def test_reserver_conflit_annuler(self):
        from .models import RendezVous, Suppression
        self.client.force_login(self.inf)
        demain = (timezone.localtime() + timedelta(days=1)).replace(hour=10, minute=0)
        quand = demain.strftime("%Y-%m-%dT%H:%M")
        r = self.client.post("/patients/P0007/rendez-vous/", {"docteur": self.doc.pk, "date_heure": quand,
                                                            "motif": "Contrôle"}, follow=True)
        self.assertContains(r, "Rendez-vous réservé")
        autre = demain.replace(minute=15).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post("/patients/P0007/rendez-vous/", {"docteur": self.doc.pk, "date_heure": autre,
                                                            "motif": "Suivi"}, follow=True)
        self.assertContains(r, "a déjà un rendez-vous")
        passe = (timezone.localtime() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post("/patients/P0007/rendez-vous/", {"docteur": self.doc.pk, "date_heure": passe,
                                                            "motif": "x"}, follow=True)
        self.assertContains(r, "dans le futur")
        r = self.client.post("/patients/P0007/rendez-vous/", {"docteur": self.doc_sud.pk, "date_heure": quand,
                                                            "motif": "x"}, follow=True)
        self.assertContains(r, "Rendez-vous refusé")
        self.assertEqual(RendezVous.objects.count(), 1)
        self.assertContains(self.client.get("/rendez-vous/"), "Élise Côté")
        self.client.post(f"/rendez-vous/{RendezVous.objects.get().pk}/annuler/")
        self.assertEqual(RendezVous.objects.count(), 0)
        self.assertEqual(Suppression.objects.get().type_objet, "rendez-vous")

    # ---- validation des mesures
    def test_mesure_d_appareil_a_valider(self):
        self.client.post("/api/accueil/scan/", json.dumps({"uid": "CAFE0007"}),
                         content_type="application/json", HTTP_X_API_KEY=CLE)
        self.client.post("/api/station/mesure/", json.dumps({"capteur": "temperature", "temperature": 36.9}),
                         content_type="application/json", HTTP_X_API_KEY=CLE)
        m = Mesure.objects.get()
        self.assertFalse(m.validee)
        self.client.force_login(self.inf)
        self.assertEqual(self.client.get("/").context["stats"]["a_valider"], 1)
        self.assertContains(self.client.get("/patients/P0007/"), "à valider")
        self.client.post("/patients/P0007/valider/", {"mesure": m.pk})
        m.refresh_from_db()
        self.assertEqual((m.validee, m.validee_par), (True, "infirmiere"))
        # une saisie du personnel est validée d'office par son auteur
        self.client.post("/patients/P0007/mesure/", {"temperature": "37.0"})
        self.assertEqual(Mesure.objects.filter(source="manuel", validee=True, validee_par="infirmiere").count(), 1)

    # ---- isolement des hôpitaux
    def test_autre_hopital_ne_peut_rien_faire(self):
        inf_sud = creer_personnel("inf.sud", hopital=self.autre)
        self.client.force_login(inf_sud)
        for url in ("/patients/P0007/carte/", "/patients/P0007/acces-mon-dossier/", "/patients/P0007/valider/"):
            self.assertEqual(self.client.post(url, {"uid": "99887766"}).status_code, 404, url)
