/*
 * Santé connectée – Pèse-personne (ESP32 Dev Module + HX711)
 * Calibration intégrée : le facteur est enregistré dans la mémoire de l'ESP32.
 *
 * Commandes dans le moniteur série (115200 bauds, fin de ligne « Nouvelle ligne ») :
 *   t        → tare (plateau vide)
 *   c 70.5   → calibrer avec une personne ou un objet de 70,5 kg posé sur la balance
 *   f        → afficher le facteur actuel
 */
#include <WiFi.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include "HX711.h"

// ============================== À MODIFIER ==============================
const bool UTILISER_WIFI     = true;
const char* WIFI_SSID        = "UNIFI_IDO2";
const char* WIFI_MDP         = "#26ccNB!#";
const char* MQTT_HOTE        = "192.168.20.143";
const uint16_t MQTT_PORT     = 1883;
const char* MQTT_UTILISATEUR = "sante";
const char* MQTT_MDP         = "sante2026";
const float FACTEUR_DEFAUT   = -22.0;     // utilisé tant qu'aucune calibration n'est enregistrée
// =======================================================================

#define DOUT_PIN 16
#define SCK_PIN  4

const char* TOPIC = "hopital/triage/poids";
const float POIDS_PRESENCE_KG = 10.0;
const float POIDS_DESCENTE_KG = 5.0;
const float ECART_STABLE_KG   = 0.2;
const int   NB_STABLES        = 4;

HX711 scale;
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
Preferences memoire;

float facteur = FACTEUR_DEFAUT;
float lectures[NB_STABLES];
int nbLectures = 0;
bool pesee_envoyee = false;
unsigned long derniereTentative = 0;

// ------------------------------------------------------------ calibration
void traiterCommande() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  cmd.toLowerCase();

  if (cmd == "t") {
    Serial.println("# Tare en cours : plateau vide...");
    scale.tare(20);
    Serial.println("# Tare terminee");

  } else if (cmd.startsWith("c")) {
    float masseKg = cmd.substring(1).toFloat();
    if (masseKg <= 0) {
      Serial.println("# Usage : c 70.5  (masse reelle en kg posee sur la balance)");
      return;
    }
    Serial.println("# Calibration en cours, ne bougez pas...");
    double brut = scale.get_value(20);            // lecture brute moins la tare
    if (brut == 0) {
      Serial.println("# Erreur : aucune variation mesuree (cablage HX711 ?)");
      return;
    }
    facteur = brut / (masseKg * 1000.0);           // lecture en grammes
    scale.set_scale(facteur);
    memoire.putFloat("facteur", facteur);
    Serial.printf("# Nouveau facteur : %.3f (enregistre)\n", facteur);
    Serial.printf("# Verification : %.2f kg\n", scale.get_units(10) / 1000.0);

  } else if (cmd == "f") {
    Serial.printf("# Facteur actuel : %.3f\n", facteur);
  }
}

// ------------------------------------------------------------ MQTT
void maintenirMqtt() {
  if (!UTILISER_WIFI || WiFi.status() != WL_CONNECTED) return;
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (millis() - derniereTentative < 5000) return;
  derniereTentative = millis();
  String id = "poids-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  const char* u = strlen(MQTT_UTILISATEUR) ? MQTT_UTILISATEUR : nullptr;
  const char* p = strlen(MQTT_MDP) ? MQTT_MDP : nullptr;
  if (mqtt.connect(id.c_str(), u, p)) Serial.println("# MQTT connecte");
  else Serial.printf("# MQTT echec (code %d)\n", mqtt.state());
}

void envoyer(float poids) {
  char json[64];
  snprintf(json, sizeof(json), "{\"capteur\":\"poids\",\"poids_kg\":%.1f}", poids);
  if (UTILISER_WIFI) {
    bool ok = mqtt.publish(TOPIC, json);
    Serial.printf("# Pesee %.1f kg %s\n", poids, ok ? "publiee" : "NON publiee (MQTT)");
  } else {
    Serial.println(json);                          // lu par le pont série du Pi
  }
}

// ------------------------------------------------------------ programme
void setup() {
  Serial.begin(115200);
  Serial.setTimeout(50);

  memoire.begin("balance", false);
  facteur = memoire.getFloat("facteur", FACTEUR_DEFAUT);

  scale.begin(DOUT_PIN, SCK_PIN);
  scale.set_scale(facteur);
  Serial.println("# Tare : plateau vide...");
  scale.tare(20);                                  // la balance doit être vide au démarrage
  Serial.printf("# Facteur utilise : %.3f\n", facteur);
  Serial.println("# Commandes : t = tare | c 70.5 = calibrer | f = facteur");

  if (UTILISER_WIFI) {
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_MDP);
    mqtt.setServer(MQTT_HOTE, MQTT_PORT);
  }
  Serial.println("# Balance prete");
}

void loop() {
  traiterCommande();
  maintenirMqtt();
  if (!scale.is_ready()) return;

  float poids = scale.get_units(5) / 1000.0;       // g → kg
  Serial.printf("# Poids : %.2f kg\n", poids);

  if (poids < POIDS_DESCENTE_KG) {                  // personne descendue : nouvelle pesée possible
    pesee_envoyee = false;
    nbLectures = 0;
  } else if (poids >= POIDS_PRESENCE_KG && !pesee_envoyee) {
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
        envoyer(somme / NB_STABLES);
        pesee_envoyee = true;
      }
    }
  }
  delay(300);
}
