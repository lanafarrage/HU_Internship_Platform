from django.apps import AppConfig


class PlacementsConfig(AppConfig):
    name = "placements"
    # Kept only so existing records stay readable in Django admin.
    verbose_name = "Old placement records (no longer used)"
