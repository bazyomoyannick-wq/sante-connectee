/*
 * Santé connectée – Toise ultrason (ESP32 Dev Module + HC-SR04)
 * -------------------------------------------------------------
 * Le capteur est fixé AU-DESSUS de la balance et pointe vers le plateau :
 *     taille = HAUTEUR_CAPTEUR_CM - distance mesurée (moyenne de 5 mesures)
 * Une MESURE est envoyée une fois par passage, quand la taille est stable
 * (variation < 2 cm sur 4 lectures) :
 *     POST /api/station/mesure/   {"capteur":"taille","taille_cm":172}
 * Django l'attribue au dernier patient badgé (carte RFID, moins de 5 minutes).
 *
 * Retour sur la LED intégrée de l'ESP32 (GPIO2) selon le code HTTP :
 *   201 : allumée 1 s (taille enregistrée)
 *   409 : 2 clignotements (aucun patient badgé) – nouvel essai tant que la personne reste dessous
 *   autre (400, 401, réseau) : 5 clignotements rapides
 *
 * ⚠️ ECHO sort du 5 V : pont diviseur ECHO → 1 kΩ → GPIO18 → 2 kΩ → GND
 * Câblage : VCC → VIN (5 V), TRIG → D5, ECHO → D18 (via pont diviseur), GND → GND
 *
 * ENVOI_PAR_API = false : envoi MQTT (hopital/triage/taille) via Node-RED, comme avant.
 *
 * Wi-Fi et clé API : configurés sans reprogrammer (voir appareil.h). Au premier
 * démarrage, la LED bleue reste allumée : rejoindre le Wi-Fi « Sante-XXXX »
 * (mdp sante1234) avec un téléphone, choisir le Wi-Fi et taper le code
 * d'activation (/admin/ → Appareils). BOOT 5 s = configuration.
 * Bibliothèques : PubSubClient, WiFiManager (tzapu).
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include "appareil.h"   // Wi-Fi (portail de configuration) + clé de l'appareil

// ============================== À MODIFIER ==============================
const float HAUTEUR_CAPTEUR_CM = 210.0;   // distance capteur → plateau de la balance

const bool  ENVOI_PAR_API    = true;                          // false = MQTT / Node-RED

const char* MQTT_HOTE        = "192.168.20.143";              // utilisé seulement si ENVOI_PAR_API = false
const uint16_t MQTT_PORT     = 1883;
const char* MQTT_UTILISATEUR = "sante";
const char* MQTT_MDP         = "sante2026";
// =======================================================================

#define TRIG_PIN 5
#define ECHO_PIN 18
#define LED_ETAT 2            // LED bleue intégrée de l'ESP32

const char* TOPIC = "hopital/triage/taille";
const int   NB_MESURES   = 5;
const float TAILLE_MIN   = 50.0;   // en dessous : personne absente
const float TAILLE_MAX   = 230.0;  // au-dessus : mesure impossible
const float ECART_STABLE = 2.0;    // cm
const int   NB_STABLES   = 4;
const unsigned long DELAI_NOUVEL_ESSAI = 5000;   // après un 409 ou une erreur

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

float lectures[NB_STABLES];
int nbLectures = 0;
bool mesureEnvoyee = false;
unsigned long dernierEchec = 0;
unsigned long derniereTentativeMqtt = 0;

// ------------------------------------------------------------ mesure
float mesurerDistance() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  long duree = pulseIn(ECHO_PIN, HIGH, 30000);   // timeout 30 ms
  if (duree == 0) return -1;
  return duree * 0.0343 / 2;
}

float distanceMoyenne() {
  float somme = 0;
  int valides = 0;
  for (int i = 0; i < NB_MESURES; i++) {
    float d = mesurerDistance();
    if (d > 2 && d < 400) { somme += d; valides++; }
    delay(60);
  }
  return valides ? somme / valides : -1;
}

// ------------------------------------------------------------ retour visuel
void clignoter(int fois, int duree) {
  for (int i = 0; i < fois; i++) {
    digitalWrite(LED_ETAT, HIGH); delay(duree);
    digitalWrite(LED_ETAT, LOW);  delay(duree);
  }
}

// ------------------------------------------------------------ envoi
void maintenirMqtt() {
  if (ENVOI_PAR_API || WiFi.status() != WL_CONNECTED) return;
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (millis() - derniereTentativeMqtt < 5000) return;
  derniereTentativeMqtt = millis();
  String id = "taille-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  if (mqtt.connect(id.c_str(), MQTT_UTILISATEUR, MQTT_MDP)) Serial.println("# MQTT connecte");
  else Serial.printf("# MQTT echec (code %d)\n", mqtt.state());
}

// Retourne le code HTTP (201 en cas de succès, 0 = serveur injoignable)
int envoyer(float taille) {
  char json[64];
  snprintf(json, sizeof(json), "{\"capteur\":\"taille\",\"taille_cm\":%.0f}", taille);

  if (!ENVOI_PAR_API) {
    bool ok = mqtt.publish(TOPIC, json);
    Serial.printf("# Taille %.0f cm %s\n", taille, ok ? "publiee (MQTT)" : "NON publiee (MQTT)");
    return ok ? 201 : 0;
  }

  if (WiFi.status() != WL_CONNECTED) return 0;
  HTTPClient http;
  http.begin(API_URL + "/api/station/mesure/");
  http.setTimeout(4000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-KEY", API_KEY);
  int code = http.POST(json);
  String reponse = code > 0 ? http.getString() : "";
  http.end();
  Serial.printf("# Taille %.0f cm -> API : %d %s\n", taille, code, reponse.c_str());
  return code > 0 ? code : 0;
}

// ------------------------------------------------------------ programme
void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(LED_ETAT, OUTPUT);
  digitalWrite(LED_ETAT, HIGH);                  // allumée : configuration / connexion Wi-Fi
  appareilDemarrer("toise");                     // Wi-Fi + clé (portail si besoin)
  digitalWrite(LED_ETAT, LOW);
  mqtt.setServer(MQTT_HOTE, MQTT_PORT);
  Serial.println(ENVOI_PAR_API ? "# Envoi : API REST" : "# Envoi : MQTT");
  Serial.println("# Toise prete");
}

void loop() {
  appareilSurveiller();                          // BOOT 5 s = configuration ; Wi-Fi perdu = redémarrage
  maintenirMqtt();

  float d = distanceMoyenne();
  if (d < 0) { delay(200); return; }             // hors de portée
  float taille = HAUTEUR_CAPTEUR_CM - d;
  Serial.printf("# Distance %.1f cm -> taille %.1f cm\n", d, taille);

  if (taille < TAILLE_MIN) {                     // personne partie : nouvelle mesure possible
    mesureEnvoyee = false;
    nbLectures = 0;
  } else if (!mesureEnvoyee && taille <= TAILLE_MAX && millis() - dernierEchec > DELAI_NOUVEL_ESSAI) {
    // Vérification côté appareil : valeur plausible et stable avant l'envoi
    for (int i = NB_STABLES - 1; i > 0; i--) lectures[i] = lectures[i - 1];
    lectures[0] = taille;
    if (nbLectures < NB_STABLES) nbLectures++;

    if (nbLectures == NB_STABLES) {
      float mini = lectures[0], maxi = lectures[0], somme = 0;
      for (int i = 0; i < NB_STABLES; i++) {
        mini = min(mini, lectures[i]);
        maxi = max(maxi, lectures[i]);
        somme += lectures[i];
      }
      if (maxi - mini < ECART_STABLE) {
        int code = envoyer(somme / NB_STABLES);
        if (code == 201) {
          mesureEnvoyee = true;
          digitalWrite(LED_ETAT, HIGH); delay(1000); digitalWrite(LED_ETAT, LOW);
        } else {
          // 409 : le patient n'a pas encore badgé ; on réessaie tant qu'il reste dessous
          clignoter(code == 409 ? 2 : 5, code == 409 ? 250 : 80);
          dernierEchec = millis();
          nbLectures = 0;
        }
      }
    }
  }
  delay(200);
}
