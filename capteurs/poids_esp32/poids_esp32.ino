/*
 * Santé connectée – Pèse-personne complet
 * ESP32 Dev Module + HX711 + LCD1602 RGB DFRobot (Gravity V2.0) + 3 LED (IMC) + calibration intégrée
 * ---------------------------------------------------------------------------------
 * Parcours du patient : carte RFID → température → balance (sous la toise).
 * 1. Le patient monte sur la balance, sous la toise : poids et taille sont mesurés ensemble.
 * 2. Poids stable → envoi sur MQTT (hopital/triage/poids) ; la toise envoie la taille.
 * 3. Node-RED attend les deux mesures, Django calcule l'IMC, Node-RED le renvoie
 *    sur hopital/triage/imc avec la taille et le poids.
 * 4. Une seule page sur le LCD :   72.4kg   172cm
 *                                  IMC 24.5 Normal
 *    et une LED s'allume (même couleur sur l'écran) :
 *      verte  : IMC normal                              18,5 à 24,9
 *      orange : un peu critique   surpoids 25 à 29,9 · obésité 30 à 39,9 · maigreur 16 à 18,4
 *      rouge  : critique          obésité morbide ≥ 40 · maigreur sévère < 16
 *
 * Mode d'envoi (ENVOI_PAR_API) :
 *   false → MQTT : hopital/triage/poids, l'IMC revient par Node-RED (hopital/triage/imc)
 *   true  → API REST de Django (HTTP) : POST /api/station/mesure/ puis
 *           GET /api/station/resultat/ jusqu'à ce que poids ET taille soient reçus
 *
 * Calibration (moniteur série, 115200 bauds, fin de ligne « New Line ») :
 *   t        → tare (plateau vide)
 *   c 72.5   → calibrer avec une personne de 72,5 kg sur la balance (facteur enregistré)
 *   f        → afficher le facteur actuel
 *
 * Câblage :
 *   HX711       : DT → D16, SCK → D4, VCC → 3V3, GND → GND
 *   LCD1602 RGB DFRobot : D (SDA) → D21, C (SCL) → D22, + → VIN (5 V), − → GND
 *   LED verte   : D25 → 220 Ω → LED → GND
 *   LED orange  : D26 → 220 Ω → LED → GND
 *   LED rouge   : D27 → 220 Ω → LED → GND
 *
 * Wi-Fi et clé API : configurés sans reprogrammer (voir appareil.h). Au premier
 * démarrage, le LCD affiche le Wi-Fi « Sante-XXXX » à rejoindre avec un téléphone
 * pour choisir le Wi-Fi et taper le code d'activation (/admin/ → Appareils).
 * Changer de Wi-Fi : automatique si l'ancien est absent ; BOOT 5 s = configuration.
 *
 * Bibliothèques : HX711 (Bogdan Necula), PubSubClient (Nick O'Leary),
 *                 DFRobot_RGBLCD1602 (DFRobot), WiFiManager (tzapu)
 * Carte : ESP32 Dev Module
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include <Wire.h>
#include "HX711.h"
#include "DFRobot_RGBLCD1602.h"
#include "appareil.h"   // Wi-Fi (portail de configuration) + clé de l'appareil

// ============================== À MODIFIER ==============================
const char* MQTT_HOTE        = "192.168.20.143";   // IP du Raspberry Pi (hostname -I)
const uint16_t MQTT_PORT     = 1883;
const char* MQTT_UTILISATEUR = "sante";
const char* MQTT_MDP         = "sante2026";
const float FACTEUR_DEFAUT   = -22.0;   // utilisé tant qu'aucune calibration n'est enregistrée

const bool  ENVOI_PAR_API    = true;                          // false = MQTT / Node-RED
// =======================================================================

// Adresse du rétroéclairage RGB selon la version de l'écran (écrite au dos) :
//   LCD1602 RGB Module V1.0 → 0x60   |   V2.0 → 0x2D
// En cas de doute, le programme « scanner I2C » affiche l'adresse réelle.
#define LCD_ADRESSE_RGB 0x2D

// ------------------------------ Broches --------------------------------
#define DOUT_PIN    16
#define SCK_PIN     4
#define LED_VERTE   25
#define LED_ORANGE   26
#define LED_ROUGE   27

// ------------------------------ MQTT -----------------------------------
const char* TOPIC_POIDS = "hopital/triage/poids";   // balance → Node-RED
const char* TOPIC_IMC   = "hopital/triage/imc";     // Node-RED → balance

// ------------------------------ Paramètres -----------------------------
const float POIDS_PRESENCE_KG = 10.0;    // au-dessus : quelqu'un est sur la balance
const float POIDS_DESCENTE_KG = 5.0;     // en dessous : la personne est descendue
const float POIDS_MAX_KG      = 300.0;   // au-dessus : lecture impossible (mauvaise calibration)
const float ECART_STABLE_KG   = 0.2;     // variation max pour un poids stable
const int   NB_STABLES        = 4;       // 4 lectures stables d'affilée
const unsigned long ATTENTE_IMC_MS    = 30000;   // délai max pour recevoir taille + IMC
const unsigned long DUREE_RESULTAT_MS = 30000;   // le résultat reste affiché 30 s

// Seuils de l'IMC (classification de l'OMS pour l'adulte)
const float IMC_MAIGREUR_SEVERE = 16.0;   // < 16      : maigreur sévère      → rouge
const float IMC_NORMAL_MIN      = 18.5;   // 16 – 18,4 : maigreur             → orange
const float IMC_SURPOIDS        = 25.0;   // 18,5 – 24,9 : normal             → verte
const float IMC_OBESITE         = 30.0;   // 25 – 29,9 : surpoids             → orange
const float IMC_OBESITE_MORBIDE = 40.0;   // 30 – 39,9 : obésité              → orange
                                          // ≥ 40      : obésité morbide      → rouge

// ------------------------------ Objets ---------------------------------
HX711 scale;
DFRobot_RGBLCD1602 lcd(LCD_ADRESSE_RGB, 16, 2);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
Preferences memoire;

float facteur = FACTEUR_DEFAUT;
float lectures[NB_STABLES];
int nbLectures = 0;
bool peseeEnvoyee = false;
float dernierPoids = 0;

bool attenteImc = false;
unsigned long debutAttenteImc = 0;
bool resultatAffiche = false;
unsigned long finResultat = 0;


unsigned long derniereInterrogation = 0;          // mode API : interrogation du résultat
const unsigned long INTERVALLE_API_MS = 1500;
const unsigned long ATTENTE_TAILLE_MS = 20000;   // ensuite on affiche avec la taille du dossier

unsigned long derniereTentative = 0;
String ligne1Affichee = "";
String ligne2Affichee = "";

// ======================================================================
//                         ÉCRAN ET LED
// ======================================================================
// N'écrit sur le LCD que si le texte change (évite le scintillement)
void afficher(String l1, String l2) {
  while (l1.length() < 16) l1 += " ";
  while (l2.length() < 16) l2 += " ";
  if (l1 != ligne1Affichee) { lcd.setCursor(0, 0); lcd.print(l1); ligne1Affichee = l1; }
  if (l2 != ligne2Affichee) { lcd.setCursor(0, 1); lcd.print(l2); ligne2Affichee = l2; }
}

// Étapes de configuration (Wi-Fi à rejoindre, activation…) sur le LCD
void afficherConfig(const String& l1, const String& l2) {
  afficher(l1.substring(0, 16), l2.substring(0, 16));
}

void eteindreLeds() {
  digitalWrite(LED_VERTE, LOW);
  digitalWrite(LED_ORANGE, LOW);
  digitalWrite(LED_ROUGE, LOW);
}

void couleurNeutre() {
  lcd.setRGB(255, 255, 255);   // blanc
}

// Allume la LED et colore l'écran selon l'IMC, retourne le libellé à afficher
String appliquerCategorie(float imc) {
  eteindreLeds();
  // ROUGE : critique
  if (imc >= IMC_OBESITE_MORBIDE) {
    digitalWrite(LED_ROUGE, HIGH);
    lcd.setRGB(255, 0, 0);
    return "Morbide";
  }
  if (imc < IMC_MAIGREUR_SEVERE) {
    digitalWrite(LED_ROUGE, HIGH);
    lcd.setRGB(255, 0, 0);
    return "Maigre!";
  }
  // VERTE : normal
  if (imc >= IMC_NORMAL_MIN && imc < IMC_SURPOIDS) {
    digitalWrite(LED_VERTE, HIGH);
    lcd.setRGB(0, 255, 0);
    return "Normal";
  }
  // ORANGE : un peu critique
  digitalWrite(LED_ORANGE, HIGH);
  lcd.setRGB(255, 120, 0);
  if (imc < IMC_NORMAL_MIN) return "Maigre";
  if (imc < IMC_OBESITE)    return "Surpoids";
  return "Obese";
}

String texteKg(float poids) {
  return "Poids: " + String(poids, 1) + " kg";
}

// Test au démarrage : chaque LED s'allume avec la même couleur d'écran
void testDemarrage() {
  afficher("Test LED", "Verte");  lcd.setRGB(0, 255, 0);   digitalWrite(LED_VERTE, HIGH); delay(700);
  eteindreLeds();
  afficher("Test LED", "Orange"); lcd.setRGB(255, 120, 0); digitalWrite(LED_ORANGE, HIGH); delay(700);
  eteindreLeds();
  afficher("Test LED", "Rouge");  lcd.setRGB(255, 0, 0);   digitalWrite(LED_ROUGE, HIGH); delay(700);
  eteindreLeds();
  couleurNeutre();
}

void effacerResultat() {
  resultatAffiche = false;
  attenteImc = false;
  eteindreLeds();
  couleurNeutre();
}

// ======================================================================
//                         CALIBRATION (moniteur série)
// ======================================================================
void traiterCommande() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  cmd.toLowerCase();

  if (cmd == "t") {
    afficher("Tare en cours", "Plateau vide !");
    Serial.println("# Tare en cours : plateau vide...");
    scale.tare(20);
    Serial.println("# Tare terminee");
    afficher("Tare terminee", "");

  } else if (cmd.startsWith("c")) {
    float masseKg = cmd.substring(1).toFloat();
    if (masseKg <= 0) {
      Serial.println("# Usage : c 72.5  (masse reelle en kg sur la balance)");
      return;
    }
    afficher("Calibration...", "Ne bougez pas");
    Serial.println("# Calibration en cours, ne bougez pas...");
    double brut = scale.get_value(20);             // lecture brute moins la tare
    if (brut == 0) {
      Serial.println("# Erreur : aucune variation mesuree (cablage HX711 ?)");
      afficher("Calibration", "ERREUR cablage");
      return;
    }
    facteur = brut / (masseKg * 1000.0);            // lecture en grammes
    scale.set_scale(facteur);
    memoire.putFloat("facteur", facteur);
    float verification = scale.get_units(10) / 1000.0;
    Serial.printf("# Nouveau facteur : %.3f (enregistre)\n", facteur);
    Serial.printf("# Verification : %.2f kg\n", verification);
    afficher("Calibration OK", texteKg(verification));
    peseeEnvoyee = true;                            // pas d'envoi MQTT pour la calibration

  } else if (cmd == "f") {
    Serial.printf("# Facteur actuel : %.3f\n", facteur);
  }
}

// ======================================================================
//                              MQTT
// ======================================================================
// Lit un nombre dans le JSON reçu, ex. lireNombre(texte, "imc")
float lireNombre(const String& texte, const char* cle) {
  String motif = String("\"") + cle + "\":";
  int position = texte.indexOf(motif.c_str());
  if (position < 0) return 0;
  return texte.substring(position + motif.length()).toFloat();
}

// Une seule page :   72.4kg   172cm
//                    IMC 24.5 Normal
void afficherResultat(int taille, float imc) {
  Serial.printf("# Resultat : poids %.1f kg, taille %d cm, IMC %.1f\n", dernierPoids, taille, imc);
  String libelle = appliquerCategorie(imc);     // LED + couleur de l'écran

  String ligne1 = String(dernierPoids, 1) + "kg";
  String fin = taille > 0 ? String(taille) + "cm" : String("--cm");
  while (ligne1.length() + fin.length() < 16) ligne1 += " ";
  String ligne2 = "IMC " + String(imc, 1) + " " + libelle;
  if (ligne2.length() > 16) ligne2 = "IMC" + String(imc, 1) + " " + libelle;   // 16 caractères max
  afficher(ligne1 + fin, ligne2);
  attenteImc = false;
  resultatAffiche = true;
  finResultat = millis() + DUREE_RESULTAT_MS;
}

// Mode MQTT – message de Node-RED : {"patient_id":"P0001","imc":24.1,"taille_cm":172,"poids_kg":72.4}
void recevoirMessage(char* topic, byte* contenu, unsigned int longueur) {
  if (String(topic) != TOPIC_IMC || !attenteImc) return;   // seulement après une pesée

  String texte = "";
  for (unsigned int i = 0; i < longueur; i++) texte += (char)contenu[i];
  float imc = lireNombre(texte, "imc");
  if (imc <= 0) return;
  afficherResultat((int)lireNombre(texte, "taille_cm"), imc);
}

// ======================================================================
//                         API REST (HTTP)
// ======================================================================
// Envoie une requête à Django ; retourne le code HTTP (0 = serveur injoignable)
int appelerApi(const char* methode, const char* chemin, const String& corps, String& reponse) {
  if (WiFi.status() != WL_CONNECTED) return 0;
  HTTPClient http;
  http.begin(API_URL + chemin);
  http.setTimeout(4000);
  http.addHeader("X-API-KEY", API_KEY);
  int code;
  if (String(methode) == "POST") {
    http.addHeader("Content-Type", "application/json");
    code = http.POST(corps);
  } else {
    code = http.GET();
  }
  reponse = code > 0 ? http.getString() : "";
  http.end();
  return code > 0 ? code : 0;
}

// Mode API : interroge Django jusqu'à ce que poids ET taille soient enregistrés
void interrogerResultat() {
  if (!ENVOI_PAR_API || !attenteImc || millis() - derniereInterrogation < INTERVALLE_API_MS) return;
  derniereInterrogation = millis();

  String reponse;
  int code = appelerApi("GET", "/api/station/resultat/", "", reponse);
  if (code != 200) return;
  bool complet = reponse.indexOf("\"complet\": true") >= 0;
  bool delaiDepasse = millis() - debutAttenteImc > ATTENTE_TAILLE_MS;
  if (complet || delaiDepasse) {                 // délai dépassé : taille du dossier
    afficherResultat((int)lireNombre(reponse, "taille_cm"), lireNombre(reponse, "imc"));
  }
}

void maintenirMqtt() {
  if (ENVOI_PAR_API || WiFi.status() != WL_CONNECTED) return;
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (millis() - derniereTentative < 5000) return;
  derniereTentative = millis();

  String id = "poids-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  const char* u = strlen(MQTT_UTILISATEUR) ? MQTT_UTILISATEUR : nullptr;
  const char* p = strlen(MQTT_MDP) ? MQTT_MDP : nullptr;
  if (mqtt.connect(id.c_str(), u, p)) {
    mqtt.subscribe(TOPIC_IMC);
    Serial.println("# MQTT connecte");
  } else {
    Serial.printf("# MQTT echec (code %d)\n", mqtt.state());
  }
}

void envoyerPoids(float poids) {
  char json[64];
  snprintf(json, sizeof(json), "{\"capteur\":\"poids\",\"poids_kg\":%.1f}", poids);
  dernierPoids = poids;

  if (ENVOI_PAR_API) {
    String reponse;
    int code = appelerApi("POST", "/api/station/mesure/", json, reponse);
    Serial.printf("# Pesee %.1f kg -> API : %d %s\n", poids, code, reponse.c_str());
    if (code == 201) {
      afficher(texteKg(poids), "Mesure taille...");
      attenteImc = true;
      debutAttenteImc = millis();
      derniereInterrogation = 0;
    } else {
      // Retour selon le code HTTP renvoyé par Django
      String message = code == 409 ? "Badgez la carte"
                     : code == 401 ? "Cle API refusee"
                     : code == 400 ? "Poids refuse"
                     : code == 0   ? "Reseau absent"
                     : "Erreur " + String(code);
      afficher(texteKg(poids), message);
      resultatAffiche = true;
      finResultat = millis() + DUREE_RESULTAT_MS;
    }
    return;
  }

  bool ok = mqtt.publish(TOPIC_POIDS, json);
  Serial.printf("# Pesee %.1f kg %s\n", poids, ok ? "publiee" : "NON publiee (MQTT)");
  if (ok) {
    afficher(texteKg(poids), "Mesure taille...");
    attenteImc = true;
    debutAttenteImc = millis();
  } else {
    afficher(texteKg(poids), "Reseau absent");
    resultatAffiche = true;
    finResultat = millis() + DUREE_RESULTAT_MS;
  }
}

// ======================================================================
//                              PROGRAMME
// ======================================================================
void setup() {
  Serial.begin(115200);
  Serial.setTimeout(50);

  pinMode(LED_VERTE, OUTPUT);
  pinMode(LED_ORANGE, OUTPUT);
  pinMode(LED_ROUGE, OUTPUT);
  eteindreLeds();

  lcd.init();
  couleurNeutre();
  afficher("Sante connectee", "Demarrage...");
  delay(800);
  testDemarrage();
  afficher("Sante connectee", "Tare: plateau vide");

  memoire.begin("balance", false);
  facteur = memoire.getFloat("facteur", FACTEUR_DEFAUT);

  scale.begin(DOUT_PIN, SCK_PIN);
  scale.set_scale(facteur);
  scale.tare(20);                                   // la balance doit être vide au démarrage
  Serial.printf("# Facteur utilise : %.3f\n", facteur);
  Serial.println("# Commandes : t = tare | c 72.5 = calibrer | f = facteur");

  appareilAfficher = afficherConfig;
  appareilDemarrer("balance");                      // Wi-Fi + clé (portail si besoin)
  delay(1500);                                      // laisse lire le nom de l'hôpital

  mqtt.setServer(MQTT_HOTE, MQTT_PORT);
  mqtt.setCallback(recevoirMessage);
  Serial.println(ENVOI_PAR_API ? "# Envoi : API REST" : "# Envoi : MQTT");
  Serial.println("# Balance prete");
}

void loop() {
  appareilSurveiller();                             // BOOT 5 s = configuration ; Wi-Fi perdu = redémarrage
  traiterCommande();
  maintenirMqtt();
  interrogerResultat();

  // L'IMC n'arrive pas : le patient n'a probablement pas badgé sa carte
  if (attenteImc && millis() - debutAttenteImc > ATTENTE_IMC_MS) {
    attenteImc = false;
    afficher(texteKg(dernierPoids), "Badgez la carte");
    resultatAffiche = true;
    finResultat = millis() + DUREE_RESULTAT_MS;
  }

  if (!scale.is_ready()) return;
  float poids = scale.get_units(5) / 1000.0;        // g → kg
  Serial.printf("# Poids : %.2f kg\n", poids);

  if (poids < POIDS_DESCENTE_KG) {
    // Personne descendue : nouvelle pesée possible
    peseeEnvoyee = false;
    nbLectures = 0;
    if (resultatAffiche && millis() < finResultat) {
      // on laisse le résultat (poids + IMC + LED) affiché encore un moment
    } else if (!attenteImc) {
      if (resultatAffiche) effacerResultat();
      afficher("Montez sur la", "balance");          // sous la toise
    }
  } else if (poids >= POIDS_PRESENCE_KG && !peseeEnvoyee) {
    // Nouvelle pesée : on efface l'ancien résultat
    if (resultatAffiche) effacerResultat();
    afficher(texteKg(poids), "Ne bougez pas...");

    for (int i = NB_STABLES - 1; i > 0; i--) lectures[i] = lectures[i - 1];
    lectures[0] = poids;
    if (nbLectures < NB_STABLES) nbLectures++;

    if (nbLectures == NB_STABLES) {
      float mini = lectures[0], maxi = lectures[0], somme = 0;
      for (int i = 0; i < NB_STABLES; i++) {
        mini = min(mini, lectures[i]);
        maxi = max(maxi, lectures[i]);
        somme += lectures[i];
      }
      if (maxi - mini < ECART_STABLE_KG) {
        float moyenne = somme / NB_STABLES;
        // Vérification côté appareil avant l'envoi (le serveur refait le contrôle)
        if (moyenne > POIDS_MAX_KG) {
          afficher(texteKg(moyenne), "Hors plage !");
        } else {
          envoyerPoids(moyenne);
        }
        peseeEnvoyee = true;
      }
    }
  }
  delay(300);
}
