/*
 * Santé connectée – Thermomètre (ESP32 Dev Module + DS18B20 + OLED 128x32)
 * ------------------------------------------------------------------------
 * Une MESURE est envoyée une seule fois, quand la sonde est stabilisée sur la peau
 * (≥ TEMP_MIN_PEAU, variation < 0,15 °C pendant 10 s) :
 *     POST /api/station/mesure/   {"capteur":"temperature","temperature":36.8}
 * Django l'attribue au dernier patient badgé (carte RFID, moins de 5 minutes).
 * Nouvelle mesure possible quand la sonde est retirée (< TEMP_REARMEMENT).
 *
 * Retour sur l'écran selon le code HTTP :
 *   201 Envoyee   409 Badgez carte   400 Refusee   401 Cle API ?   0 Reseau ?
 *
 * Câblage :
 *   DS18B20 : DATA (jaune) → D4, rouge → 3V3, noir → GND, résistance 4,7 kΩ entre DATA et 3V3
 *   OLED    : SDA → D21, SCL → D22, VCC → 3V3, GND → GND
 *
 * Wi-Fi et clé API : configurés sans reprogrammer (voir appareil.h). Au premier
 * démarrage, l'écran affiche le Wi-Fi « Sante-XXXX » à rejoindre avec un
 * téléphone pour choisir le Wi-Fi et taper le code d'activation (/admin/ → Appareils).
 *
 * Bibliothèques : OneWire, DallasTemperature, Adafruit SSD1306, Adafruit GFX Library,
 * WiFiManager (tzapu). Carte : ESP32 Dev Module
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "appareil.h"   // Wi-Fi (portail de configuration) + clé de l'appareil

// ============================== À MODIFIER ==============================
const float TEMP_MIN_PEAU   = 34.0;   // sonde au contact de la peau (30.0 pour une démo à la main)
const float TEMP_REARMEMENT = 32.0;   // sonde retirée : nouvelle mesure possible (28.0 en démo)
// =======================================================================

#define ONE_WIRE_PIN 4
#define OLED_ADRESSE 0x3C

const float TEMP_MAX       = 43.0;    // au-delà : lecture impossible, on n'envoie pas
const float ECART_STABLE   = 0.15;
const int   NB_LECTURES    = 10;      // 10 lectures à 1 s = 10 s de stabilité

OneWire oneWire(ONE_WIRE_PIN);
DallasTemperature sonde(&oneWire);
Adafruit_SSD1306 ecran(128, 32, &Wire, -1);

float historique[NB_LECTURES];
int nbLectures = 0;
bool mesureEnvoyee = false;
String etat = "";                     // affiché à droite de « Temperature »

void afficher(float t) {
  ecran.clearDisplay();
  ecran.setTextSize(1);
  ecran.setCursor(0, 0);
  ecran.print("Temperature ");
  ecran.print(etat);
  ecran.setCursor(0, 14);
  ecran.setTextSize(2);
  if (t == DEVICE_DISCONNECTED_C) {
    ecran.print("Erreur");
  } else {
    ecran.print(t, 1);
    ecran.print((char)248);
    ecran.print("C");
  }
  ecran.display();
}

// Étapes de configuration (Wi-Fi à rejoindre, activation…) sur l'écran
void afficherConfig(const String& l1, const String& l2) {
  ecran.clearDisplay();
  ecran.setTextSize(1);
  ecran.setCursor(0, 0);
  ecran.print(l1);
  ecran.setCursor(0, 20);
  ecran.print(l2);
  ecran.display();
}

// Retourne le code HTTP (0 = serveur injoignable)
int envoyerTemperature(float t) {
  if (WiFi.status() != WL_CONNECTED) return 0;   // reconnexion automatique en arrière-plan
  char json[80];
  snprintf(json, sizeof(json), "{\"capteur\":\"temperature\",\"temperature\":%.1f}", t);
  HTTPClient http;
  http.begin(API_URL + "/api/station/mesure/");
  http.setTimeout(4000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-KEY", API_KEY);
  int code = http.POST(json);
  String reponse = code > 0 ? http.getString() : "";
  http.end();
  Serial.printf("# Temperature %.1f -> API : %d %s\n", t, code, reponse.c_str());
  return code > 0 ? code : 0;
}

String texteCode(int code) {
  switch (code) {
    case 201: return "Envoyee";
    case 409: return "Badgez";
    case 400: return "Refusee";
    case 401: return "Cle API?";
    case 0:   return "Reseau?";
    default:  return "Err " + String(code);
  }
}

void setup() {
  Serial.begin(115200);
  sonde.begin();
  if (!ecran.begin(SSD1306_SWITCHCAPVCC, OLED_ADRESSE)) Serial.println("# Ecran OLED non detecte");
  ecran.cp437(true);
  ecran.setTextColor(SSD1306_WHITE);
  appareilAfficher = afficherConfig;
  appareilDemarrer("temperature");
  delay(1500);                                   // laisse lire le nom de l'hôpital
  etat = "";
  Serial.println("# Thermometre pret");
}

void loop() {
  appareilSurveiller();                          // BOOT 5 s = configuration ; Wi-Fi perdu = redémarrage
  sonde.requestTemperatures();
  float t = sonde.getTempCByIndex(0);

  if (t == DEVICE_DISCONNECTED_C || t == 85.0) {   // sonde absente ou lecture de démarrage
    afficher(DEVICE_DISCONNECTED_C);
    nbLectures = 0;
    delay(1000);
    return;
  }

  for (int i = NB_LECTURES - 1; i > 0; i--) historique[i] = historique[i - 1];
  historique[0] = t;
  if (nbLectures < NB_LECTURES) nbLectures++;

  if (t < TEMP_REARMEMENT && mesureEnvoyee) {       // sonde retirée
    mesureEnvoyee = false;
    etat = "";
  }

  // Vérification côté appareil : sonde au contact, valeur plausible et stable
  if (!mesureEnvoyee && t >= TEMP_MIN_PEAU && t <= TEMP_MAX) {
    etat = "...";
    if (nbLectures == NB_LECTURES) {
      float mini = historique[0], maxi = historique[0], somme = 0;
      for (int i = 0; i < NB_LECTURES; i++) {
        mini = min(mini, historique[i]);
        maxi = max(maxi, historique[i]);
        somme += historique[i];
      }
      if (maxi - mini < ECART_STABLE) {
        float moyenne = somme / NB_LECTURES;
        int code = envoyerTemperature(moyenne);
        etat = texteCode(code);
        // On ne recommence que si l'envoi a réussi ; sinon nouvel essai dans 10 s
        if (code == 201) mesureEnvoyee = true;
        else nbLectures = 0;
      }
    }
  } else if (!mesureEnvoyee && t > TEMP_MAX) {
    etat = "Hors plage";
  }

  afficher(t);
  delay(1000);
}
