/*
 * Santé connectée – Lecteur RFID (ESP32 Dev Module + RC522)
 * ---------------------------------------------------------
 * Le patient badge sa carte → POST /api/accueil/scan/ (API REST de Django).
 * La réponse de Django commande les LED et le buzzer :
 *   200 + accepte=true  → LED verte + bip court  (patient identifié pour 5 minutes)
 *   200 + accepte=false → LED rouge + bip long   (carte inconnue, dirigée vers l'inscription)
 *   401                 → LED rouge clignote 3 fois (clé API refusée)
 *   0 / autre           → les deux LED clignotent  (serveur injoignable ou erreur)
 *
 * Câblage RC522 → ESP32 (toujours en 3,3 V) :
 *   SDA → D5   SCK → D18   MOSI → D23   MISO → D19   RST → D27   3.3V → 3V3   GND → GND
 * LED verte → D25 (220 Ω), LED rouge → D26 (220 Ω), buzzer actif → D33
 *
 * Wi-Fi et clé API : plus rien à écrire dans le code. Au premier démarrage, l'ESP32
 * crée le Wi-Fi « Sante-XXXX » (mdp sante1234) : on y choisit le Wi-Fi et on
 * tape le code d'activation donné par /admin/ → Appareils (voir appareil.h).
 * Changer de Wi-Fi : automatique si l'ancien est absent ; BOOT 5 s = configuration.
 *
 * Bibliothèques : MFRC522 (GithubCommunity), WiFiManager (tzapu). Carte : ESP32 Dev Module.
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <SPI.h>
#include <MFRC522.h>
#include "appareil.h"   // Wi-Fi (portail de configuration) + clé de l'appareil

#define SS_PIN     5
#define RST_PIN    27
#define LED_VERTE  25
#define LED_ROUGE  26
#define BUZZER     33

MFRC522 rfid(SS_PIN, RST_PIN);
String dernierUid = "";
unsigned long derniereLecture = 0;
const unsigned long DELAI_MEME_CARTE = 3000;   // évite d'envoyer 10 fois la même carte

// ------------------------------------------------------------ retour visuel
void signal(int led, int dureeBip) {
  digitalWrite(led, HIGH);
  digitalWrite(BUZZER, HIGH);
  delay(dureeBip);
  digitalWrite(BUZZER, LOW);
  delay(1500 - dureeBip);
  digitalWrite(led, LOW);
}

void clignoter(int led1, int led2, int fois) {
  for (int i = 0; i < fois; i++) {
    digitalWrite(led1, HIGH); digitalWrite(led2, HIGH); delay(150);
    digitalWrite(led1, LOW);  digitalWrite(led2, LOW);  delay(150);
  }
}

// ------------------------------------------------------------ réseau
// Retourne le code HTTP (0 = serveur injoignable) et la réponse dans « reponse »
int envoyerUid(const String& uid, String& reponse) {
  if (WiFi.status() != WL_CONNECTED) return 0;   // reconnexion automatique en arrière-plan
  HTTPClient http;
  http.begin(API_URL + "/api/accueil/scan/");
  http.setTimeout(4000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-KEY", API_KEY);
  int code = http.POST("{\"uid\":\"" + uid + "\"}");
  reponse = code > 0 ? http.getString() : "";
  http.end();
  return code > 0 ? code : 0;
}

// ------------------------------------------------------------ programme
void setup() {
  Serial.begin(115200);
  pinMode(LED_VERTE, OUTPUT);
  pinMode(LED_ROUGE, OUTPUT);
  pinMode(BUZZER, OUTPUT);
  SPI.begin();
  rfid.PCD_Init();
  clignoter(LED_VERTE, LED_ROUGE, 2);           // test des LED au démarrage
  digitalWrite(LED_ROUGE, HIGH);                // rouge fixe : configuration / connexion Wi-Fi
  appareilDemarrer("rfid");
  digitalWrite(LED_ROUGE, LOW);
  Serial.println("# Lecteur RFID pret");
}

void loop() {
  appareilSurveiller();                         // BOOT 5 s = configuration ; Wi-Fi perdu = redémarrage
  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) return;

  String uid = "";
  for (byte i = 0; i < rfid.uid.size; i++) {
    if (rfid.uid.uidByte[i] < 0x10) uid += "0";
    uid += String(rfid.uid.uidByte[i], HEX);
  }
  uid.toUpperCase();
  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();

  // Vérification côté appareil : UID de 8 caractères minimum, pas de doublon rapproché
  if (uid.length() < 8) { Serial.println("# UID invalide : " + uid); return; }
  if (uid == dernierUid && millis() - derniereLecture < DELAI_MEME_CARTE) return;
  dernierUid = uid;
  derniereLecture = millis();

  String reponse;
  int code = envoyerUid(uid, reponse);
  Serial.printf("# Carte %s -> API : %d %s\n", uid.c_str(), code, reponse.c_str());

  if (code == 200 && reponse.indexOf("\"accepte\": true") >= 0) {
    signal(LED_VERTE, 100);                     // carte reconnue
  } else if (code == 200) {
    signal(LED_ROUGE, 600);                     // carte inconnue
  } else if (code == 401) {
    Serial.println("# Cle refusee : appareil desactive ? Maintenir BOOT 5 s pour un nouveau code");
    clignoter(LED_ROUGE, LED_ROUGE, 3);
  } else {
    Serial.println(code == 0 ? "# Serveur injoignable" : "# Erreur serveur");
    clignoter(LED_VERTE, LED_ROUGE, 3);
  }
}
