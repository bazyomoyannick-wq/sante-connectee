/*
 * Santé connectée – Thermomètre (Seeeduino + DS18B20 + OLED 128x32)
 * -----------------------------------------------------------------
 * Reprend ton code thermomètre. Le Seeeduino est branché en USB sur le
 * Raspberry Pi ; pont_serie_mqtt.py publie ses messages sur MQTT.
 *
 * La température affichée change en continu, mais une MESURE n'est envoyée
 * qu'une fois la sonde stabilisée sur la peau (≥ 34 °C, variation < 0,15 °C
 * sur 10 s) :
 *   {"capteur":"temperature","temperature":36.8}
 * Une nouvelle mesure redevient possible quand la sonde est retirée (< 32 °C).
 *
 * Câblage : DS18B20 DATA → D2 (résistance 4,7 kΩ entre DATA et 3,3 V)
 *           OLED SDA/SCL → broches I2C du Seeeduino
 */
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#define ONE_WIRE_PIN D2
#define OLED_ADDRESS 0x3C

const float TEMP_MIN_PEAU   = 34.0;   // en dessous : sonde pas au contact
const float TEMP_REARMEMENT = 32.0;   // sonde retirée → nouvelle mesure possible
const float ECART_STABLE    = 0.15;
const int   NB_LECTURES     = 10;     // 10 lectures à 1 s = 10 s de stabilité

OneWire oneWire(ONE_WIRE_PIN);
DallasTemperature sensors(&oneWire);
Adafruit_SSD1306 display(128, 32, &Wire, -1);

float historique[NB_LECTURES];
int nbLectures = 0;
bool mesureEnvoyee = false;

void afficher(float t, const char* etat) {
  display.clearDisplay();
  display.setCursor(0, 0);
  display.setTextSize(1);
  display.print("Temperature  ");
  display.print(etat);
  display.setCursor(0, 14);
  display.setTextSize(2);
  if (t == DEVICE_DISCONNECTED_C) {
    display.print("Erreur");
  } else {
    display.print(t, 1);
    display.print((char)248);   // symbole du degré
    display.print("C");
  }
  display.display();
}

void setup() {
  Serial.begin(115200);
  sensors.begin();
  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDRESS)) {
    Serial.println("# Erreur : ecran OLED non detecte");
  }
  display.cp437(true);
  display.setTextColor(SSD1306_WHITE);
  Serial.println("# Thermometre pret");
}

void loop() {
  sensors.requestTemperatures();
  float t = sensors.getTempCByIndex(0);

  if (t == DEVICE_DISCONNECTED_C || t == 85.0) {
    afficher(DEVICE_DISCONNECTED_C, "");
    Serial.println("# Erreur : capteur non detecte");
    nbLectures = 0;
    delay(1000);
    return;
  }

  // Historique glissant des 10 dernières lectures
  for (int i = NB_LECTURES - 1; i > 0; i--) historique[i] = historique[i - 1];
  historique[0] = t;
  if (nbLectures < NB_LECTURES) nbLectures++;

  if (t < TEMP_REARMEMENT) mesureEnvoyee = false;     // sonde retirée

  const char* etat = "";
  if (mesureEnvoyee) {
    etat = "OK";
  } else if (t >= TEMP_MIN_PEAU && nbLectures == NB_LECTURES) {
    float mini = historique[0], maxi = historique[0], somme = 0;
    for (int i = 0; i < NB_LECTURES; i++) {
      mini = min(mini, historique[i]);
      maxi = max(maxi, historique[i]);
      somme += historique[i];
    }
    if (maxi - mini < ECART_STABLE) {
      float moyenne = somme / NB_LECTURES;
      Serial.print("{\"capteur\":\"temperature\",\"temperature\":");
      Serial.print(moyenne, 1);
      Serial.println("}");
      mesureEnvoyee = true;
      etat = "OK";
    } else {
      etat = "...";       // en cours de stabilisation
    }
  } else if (t >= TEMP_MIN_PEAU) {
    etat = "...";
  }

  afficher(t, etat);
  delay(1000);
}
