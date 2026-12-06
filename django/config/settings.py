"""
Paramètres Django – projet Santé connectée.

Les valeurs sensibles se lisent dans des variables d'environnement
(voir le fichier .env.exemple à la racine du dossier django/).
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(nom, defaut=None):
    return os.environ.get(nom, defaut)


# Charge un fichier .env simple (CLE=valeur) s'il existe, sans dépendance externe.
_fichier_env = BASE_DIR / ".env"
if _fichier_env.exists():
    # utf-8-sig : accepte aussi un .env écrit par PowerShell (avec BOM)
    for ligne in _fichier_env.read_text(encoding="utf-8-sig").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip())

SECRET_KEY = _env("DJANGO_SECRET_KEY", "changez-moi-cle-de-developpement")
DEBUG = _env("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = [h.strip() for h in _env("DJANGO_ALLOWED_HOSTS", "*").split(",") if h.strip()]

# Clé partagée avec Node-RED : chaque requête vers /api/ doit l'envoyer
# dans l'en-tête X-API-KEY.
API_KEY = _env("SANTE_API_KEY", "cle-node-red-a-changer")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clinique",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "clinique.journal.UtilisateurCourantMiddleware",   # historique des suppressions
    "django.contrib.messages.middleware.MessageMiddleware",
    "clinique.securite.InactiviteMiddleware",          # déconnexion après inactivité
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "clinique.hopitaux.hopital_contexte",   # nom, couleur et logo de l'hôpital
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# PostgreSQL par défaut (même base que celle interrogée par Node-RED).
# DB_ENGINE=sqlite permet de tester sans PostgreSQL.
if _env("DB_ENGINE", "postgres") == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _env("PGDATABASE", "sante_connectee"),
            "USER": _env("PGUSER", "sante"),
            "PASSWORD": _env("PGPASSWORD", "sante_mdp"),
            "HOST": _env("PGHOST", "localhost"),
            "PORT": _env("PGPORT", "5432"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "fr-ca"
TIME_ZONE = "America/Halifax"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Fichiers téléversés (logos des hôpitaux)
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/connexion/"
LOGIN_REDIRECT_URL = "/"            # après connexion : tableau de bord

# ---------------------------------------------------------------- sécurité (niveau 1)
# 5 mots de passe erronés en 15 min → identifiant bloqué 15 min
AUTHENTICATION_BACKENDS = ["clinique.securite.BackendAvecVerrou"]
# Déconnexion automatique après ce nombre de minutes sans action
INACTIVITE_MINUTES = int(_env("INACTIVITE_MINUTES", "15"))
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# Sauvegardes de la base (commande « sauvegarder »)
DOSSIER_SAUVEGARDES = _env("DOSSIER_SAUVEGARDES", str(BASE_DIR.parent / "sauvegardes"))
