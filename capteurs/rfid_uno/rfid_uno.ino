/*
 * Santé connectée – Lecteur RFID (Arduino Uno + RC522)
 * ----------------------------------------------------
 * L'Uno n'a pas de Wi-Fi : il est branché en USB sur le Raspberry Pi.
 * Le programme pont_serie_mqtt.py (sur le Pi) lit ses messages et les publie sur MQTT.
 *
 * Envoie sur le port série (une ligne JSON par carte) :
 *   {"capteur":"rfid","uid":"9A3F12C4"}
 * Reçoit du Pi la décision de Django :
 *   OK      → LED verte + bip court
 *   REFUS   → LED rouge + bip long
 *
 * Câblage RC522 → Uno (comme ton code de test) :
 *   SDA → 10   SCK → 13   MOSI → 11   MISO → 12   RST → 9   3.3V → 3.3V (pas 5 V)   GND → GND
 * Optionnel : LED verte → 7, LED rouge → 6 (avec 220 Ω), buzzer actif → 5
 * (la LED intégrée 13 n'est pas utilisable : la broche 13 sert d'horloge SPI au RC522)
 */
#include <SPI.h>
#include <MFRC522.h>

#define SS_PIN      10
#define RST_PIN     9
#define LED_VERTE   7
#define LED_ROUGE   6
#define BUZZER      5

MFRC522 rfid(SS_PIN, RST_PIN);

String dernierUid = "";
unsigned long derniereLecture = 0;
const unsigned long DELAI_MEME_CARTE = 3000;   // évite d'envoyer 10 fois la même carte

void signal(int led, int dureeBip) {
  digitalWrite(led, HIGH);
  digitalWrite(BUZZER, HIGH);
  delay(dureeBip);
  digitalWrite(BUZZER, LOW);
  delay(1500 - dureeBip);
  digitalWrite(led, LOW);
}

void setup() {
  Serial.begin(115200);
  SPI.begin();
  rfid.PCD_Init();
  pinMode(LED_VERTE, OUTPUT);
  pinMode(LED_ROUGE, OUTPUT);
  pinMode(BUZZER, OUTPUT);
  Serial.println("# Lecteur RFID pret");   // les lignes « # » sont ignorées par le pont
}

void loop() {
  // Réponse du Pi (décision de Django)
  if (Serial.available()) {
    String reponse = Serial.readStringUntil('\n');
    reponse.trim();
    if (reponse == "OK") signal(LED_VERTE, 100);
    else if (reponse == "REFUS") signal(LED_ROUGE, 600);
  }

  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) return;

  String uid = "";
  for (byte i = 0; i < rfid.uid.size; i++) {
    if (rfid.uid.uidByte[i] < 0x10) uid += "0";
    uid += String(rfid.uid.uidByte[i], HEX);
  }
  uid.toUpperCase();
  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();

  if (uid == dernierUid && millis() - derniereLecture < DELAI_MEME_CARTE) return;
  dernierUid = uid;
  derniereLecture = millis();

  Serial.print("{\"capteur\":\"rfid\",\"uid\":\"");
  Serial.print(uid);
  Serial.println("\"}");
}
