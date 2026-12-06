/*
 * appareil.h – Santé connectée : Wi-Fi sans reprogrammer + appairage avec l'hôpital
 * ---------------------------------------------------------------------------------
 * À copier dans le dossier de CHAQUE programme ESP32 (il apparaît comme un onglet
 * dans l'IDE Arduino). Bibliothèque à installer : « WiFiManager » de tzapu (2.0.x).
 *
 * PREMIÈRE MISE EN SERVICE (équipement neuf, acheté par un hôpital)
 *   1. L'administrateur de l'hôpital ajoute l'appareil dans /admin/ → Appareils :
 *      un code d'activation de 8 caractères s'affiche (ex. K7M2-PQ9R).
 *   2. L'ESP32 sans clé crée son propre Wi-Fi « Sante-XXXX »
 *      (mot de passe : sante1234). Avec un téléphone, on s'y connecte : la page
 *      de configuration s'ouvre (sinon : http://192.168.4.1).
 *   3. « Configure WiFi » : on choisit le Wi-Fi de l'hôpital, son mot de passe,
 *      l'adresse du serveur et le code d'activation → « Save ».
 *   4. L'ESP32 appelle POST /api/appareils/activer/ et reçoit SA clé, rangée dans
 *      sa mémoire (Preferences). Il appartient désormais à cet hôpital.
 *
 * CHANGEMENT DE WI-FI (nouveau routeur, nouveau mot de passe, appareil déplacé)
 *   Le Wi-Fi enregistré ne répond plus pendant 20 s → l'ESP32 rouvre tout seul
 *   « Sante-XXXX » : on choisit le nouveau Wi-Fi, on laisse le code VIDE.
 *   La clé est conservée : pas de reprogrammation, pas de nouvelle activation.
 *   Le Wi-Fi disparaît pendant le fonctionnement → redémarrage après 2 minutes,
 *   puis même procédure.
 *
 * RÉINITIALISER / CHANGER D'HÔPITAL / CHANGER L'ADRESSE DU SERVEUR
 *   Maintenir le bouton BOOT 5 secondes (appareil allumé) → le portail s'ouvre.
 *   Clé refusée par le serveur (appareil désactivé ou remplacé) → le portail
 *   s'ouvre aussi, pour taper un nouveau code.
 *
 * Utilisation dans le programme :
 *   #include "appareil.h"
 *   setup() : appareilAfficher = maFonction;   // facultatif : messages sur l'écran
 *             appareilDemarrer("balance");      // rfid | temperature | balance | toise
 *   loop()  : appareilSurveiller();
 *   Les variables API_URL et API_KEY s'utilisent comme avant.
 */
#pragma once
#include <WiFi.h>
#include <WiFiManager.h>
#include <HTTPClient.h>
#include <Preferences.h>

#ifndef SERVEUR_PAR_DEFAUT
#define SERVEUR_PAR_DEFAUT "http://192.168.20.143:8000"   // proposé sur la page de configuration
#endif
#define MDP_PORTAIL     "sante1234"     // mot de passe du Wi-Fi « Sante-XXXX »
#define BOUTON_CONFIG   0               // bouton BOOT de l'ESP32
#define DUREE_APPUI_MS  5000            // BOOT maintenu 5 s → configuration
#define WIFI_PERDU_MS   120000          // Wi-Fi absent 2 min → redémarrage

String API_URL;          // ex. http://192.168.20.143:8000
String API_KEY;          // clé PROPRE à cet appareil (reçue à l'activation)
String NOM_HOPITAL;      // affiché au démarrage

// Facultatif : le programme peut afficher les étapes sur son écran (OLED, LCD).
void (*appareilAfficher)(const String& ligne1, const String& ligne2) = nullptr;

static unsigned long _appuiDepuis = 0;
static unsigned long _wifiPerduDepuis = 0;

static void appareilMessage(const String& l1, const String& l2) {
  Serial.println("# " + l1 + " " + l2);
  if (appareilAfficher) appareilAfficher(l1, l2);
}

static String appareilNomPortail() {
  String mac = WiFi.macAddress();          // AA:BB:CC:DD:EE:FF
  mac.replace(":", "");
  return "Sante-" + mac.substring(8);          // ex. Sante-EECC (tient sur un LCD 16 car.)
}

// Garde lettres et chiffres (le code peut être tapé avec un tiret ou en minuscules)
static String appareilNettoyerCode(const char* brut) {
  String code;
  for (const char* c = brut; *c; c++) {
    if (isalnum((unsigned char)*c)) code += (char)toupper((unsigned char)*c);
  }
  return code;
}

// Lit "champ": "valeur" dans une réponse JSON simple ; les accents (é…) deviennent e, a…
static String appareilChampJson(const String& json, const char* champ) {
  int i = json.indexOf(String("\"") + champ + "\"");
  if (i < 0) return "";
  i = json.indexOf(':', i);
  int debut = json.indexOf('"', i) + 1;
  int fin = json.indexOf('"', debut);
  if (debut <= 0 || fin < 0) return "";
  String brut = json.substring(debut, fin), propre;
  for (unsigned int k = 0; k < brut.length(); k++) {
    if (brut[k] == '\\' && k + 5 < brut.length() && brut[k + 1] == 'u') {
      long cp = strtol(brut.substring(k + 2, k + 6).c_str(), nullptr, 16);
      const char* table = "AAAAAAACEEEEIIIIDNOOOOOxOUUUUYTsaaaaaaaceeeeiiiidnooooo/ouuuuyty";
      propre += (cp >= 0xC0 && cp <= 0xFF) ? table[cp - 0xC0] : '?';
      k += 5;
    } else {
      propre += brut[k];
    }
  }
  return propre;
}

// POST /api/appareils/activer/ → 201 et la clé de l'appareil
static int appareilActiver(const String& code, const char* type) {
  HTTPClient http;
  http.begin(API_URL + "/api/appareils/activer/");
  http.setTimeout(5000);
  http.addHeader("Content-Type", "application/json");
  String corps = "{\"code\":\"" + code + "\",\"mac\":\"" + WiFi.macAddress() + "\",\"type\":\"" + type + "\"}";
  int r = http.POST(corps);
  String reponse = r > 0 ? http.getString() : "";
  http.end();
  Serial.printf("# Activation -> %d %s\n", r, reponse.c_str());
  if (r == 201) {
    API_KEY = appareilChampJson(reponse, "cle");
    NOM_HOPITAL = appareilChampJson(reponse, "hopital");
  }
  return r > 0 ? r : 0;
}

// GET /api/appareils/moi/ → 200 (clé valide), 401 (appareil désactivé ou remplacé), 0 (serveur absent)
static int appareilVerifierCle() {
  HTTPClient http;
  http.begin(API_URL + "/api/appareils/moi/");
  http.setTimeout(5000);
  http.addHeader("X-API-KEY", API_KEY);
  int r = http.GET();
  String reponse = r > 0 ? http.getString() : "";
  http.end();
  if (r == 200) NOM_HOPITAL = appareilChampJson(reponse, "hopital");
  return r > 0 ? r : 0;
}

// Ne rend la main que lorsque l'appareil est sur le Wi-Fi ET possède sa clé.
void appareilDemarrer(const char* type) {
  pinMode(BOUTON_CONFIG, INPUT_PULLUP);
  WiFi.mode(WIFI_STA);
  Preferences prefs;
  prefs.begin("appareil", false);
  API_URL = prefs.getString("url", SERVEUR_PAR_DEFAUT);
  API_KEY = prefs.getString("cle", "");
  bool ouvrirPortail = prefs.getBool("config", false) || API_KEY == "";
  prefs.putBool("config", false);
  String portail = appareilNomPortail();

  while (true) {
    WiFiManager wm;
    WiFiManagerParameter pUrl("url", "Adresse du serveur", API_URL.c_str(), 80);
    WiFiManagerParameter pCode("code", "Code d'activation (laisser vide pour changer seulement le Wi-Fi)", "", 12);
    wm.addParameter(&pUrl);
    wm.addParameter(&pCode);
    wm.setTitle("Sante connectee");
    wm.setConnectTimeout(20);           // Wi-Fi enregistré absent 20 s → portail
    wm.setConfigPortalTimeout(300);     // personne ne configure pendant 5 min → redémarrage
    wm.setBreakAfterConfig(true);
    bool enregistre = false;
    wm.setSaveParamsCallback([&enregistre]() { enregistre = true; });
    wm.setAPCallback([portail](WiFiManager*) { appareilMessage("WiFi " + portail, "mdp " MDP_PORTAIL); });

    appareilMessage("Connexion WiFi", "");
    bool connecte = ouvrirPortail ? wm.startConfigPortal(portail.c_str(), MDP_PORTAIL)
                                  : wm.autoConnect(portail.c_str(), MDP_PORTAIL);
    ouvrirPortail = false;

    if (enregistre) {
      String url = pUrl.getValue();
      url.trim();
      while (url.endsWith("/")) url.remove(url.length() - 1);
      if (url.startsWith("http")) { API_URL = url; prefs.putString("url", API_URL); }
    }
    if (!connecte || WiFi.status() != WL_CONNECTED) {
      appareilMessage("WiFi absent", "redemarrage");
      delay(3000);
      ESP.restart();
    }

    String code = appareilNettoyerCode(pCode.getValue());
    if (code.length() > 0) {
      appareilMessage("Activation", code);
      int r = appareilActiver(code, type);
      if (r != 201) {
        appareilMessage(r == 404 ? "Code refuse" : r == 409 ? "Mauvais appareil" : "Serveur absent",
                        "code HTTP " + String(r));
        delay(4000);
        ouvrirPortail = true;           // on redemande un code
        continue;
      }
      prefs.putString("cle", API_KEY);
      appareilMessage("Active :", NOM_HOPITAL);
      delay(2000);
    }
    if (API_KEY == "") {
      appareilMessage("Code requis", "voir /admin/");
      delay(3000);
      ouvrirPortail = true;
      continue;
    }

    int r = appareilVerifierCle();
    if (r == 401) {                     // désactivé ou remplacé dans /admin/
      API_KEY = "";
      prefs.remove("cle");
      appareilMessage("Cle refusee", "nouveau code");
      delay(3000);
      ouvrirPortail = true;
      continue;
    }
    appareilMessage(r == 200 ? NOM_HOPITAL : "Serveur absent", WiFi.localIP().toString());
    break;
  }
  prefs.end();
  WiFi.setAutoReconnect(true);
}

// À appeler dans loop() : bouton BOOT 5 s → configuration ; Wi-Fi perdu 2 min → redémarrage.
void appareilSurveiller() {
  if (digitalRead(BOUTON_CONFIG) == LOW) {
    if (_appuiDepuis == 0) _appuiDepuis = millis();
    if (millis() - _appuiDepuis > DUREE_APPUI_MS) {
      Preferences prefs;
      prefs.begin("appareil", false);
      prefs.putBool("config", true);
      prefs.end();
      appareilMessage("Configuration", "redemarrage");
      delay(1000);
      ESP.restart();
    }
  } else {
    _appuiDepuis = 0;
  }

  if (WiFi.status() == WL_CONNECTED) {
    _wifiPerduDepuis = 0;
  } else if (_wifiPerduDepuis == 0) {
    _wifiPerduDepuis = millis();
  } else if (millis() - _wifiPerduDepuis > WIFI_PERDU_MS) {
    appareilMessage("WiFi perdu", "redemarrage");
    delay(1000);
    ESP.restart();                      // au redémarrage : portail si le Wi-Fi a changé
  }
}
