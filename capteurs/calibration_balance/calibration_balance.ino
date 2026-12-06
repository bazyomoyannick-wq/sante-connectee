/*
 * Calibration du pèse-personne HX711 (à faire une seule fois)
 * ------------------------------------------------------------
 * 1. Téléversez ce programme, ouvrez le moniteur série à 115200 bauds
 *    (fin de ligne : « Nouvelle ligne »).
 * 2. Laissez le plateau VIDE pendant la tare.
 * 3. Posez un objet de masse connue (ex. pack d'eau de 6 kg, ou une personne
 *    pesée sur un pèse-personne du commerce), puis tapez sa masse en kg et Entrée.
 * 4. Recopiez le facteur affiché dans FACTEUR_BALANCE du programme station_triage.
 *
 * Plus la masse de référence est lourde, plus la calibration est précise.
 */
#include "HX711.h"

#define HX711_DOUT_PIN 16
#define HX711_SCK_PIN  4

HX711 balance;

void setup() {
  Serial.begin(115200);
  balance.begin(HX711_DOUT_PIN, HX711_SCK_PIN);
  delay(500);
  Serial.println("Tare en cours : plateau vide...");
  balance.set_scale();     // facteur 1 : lectures brutes
  balance.tare(20);
  Serial.println("Posez une masse connue puis tapez sa valeur en kg (ex. 6.0) :");
}

void loop() {
  if (Serial.available()) {
    float masseKg = Serial.parseFloat();
    while (Serial.available()) Serial.read();
    if (masseKg <= 0) return;

    float brut = balance.get_value(20);          // lecture brute moins la tare
    float facteur = brut / (masseKg * 1000.0);   // pour une lecture en grammes
    balance.set_scale(facteur);

    Serial.printf("Lecture brute : %.0f\n", brut);
    Serial.printf(">>> FACTEUR_BALANCE = %.2f\n", facteur);
    Serial.printf("Verification : %.2f kg\n", balance.get_units(10) / 1000.0);
    Serial.println("Posez une autre masse pour verifier, ou recopiez le facteur.");
  }

  static unsigned long dernier = 0;
  if (millis() - dernier > 2000 && balance.is_ready()) {
    dernier = millis();
    Serial.printf("Lecture actuelle : %.2f kg\n", balance.get_units(5) / 1000.0);
  }
}
