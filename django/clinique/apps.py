from django.apps import AppConfig


class CliniqueConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "clinique"

    def ready(self):
        from .journal import brancher_signaux

        brancher_signaux()
