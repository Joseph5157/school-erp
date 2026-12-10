from django.apps import AppConfig


class FeesConfig(AppConfig):
    """Fees (Phase 3, ADR 0030). Reads core records and never changes them."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "fees"
