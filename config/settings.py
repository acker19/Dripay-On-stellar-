import os

if os.getenv("DJANGO_ENV", "development").lower() in {"prod", "production"}:
    from .settings_prod import *
else:
    from .settings_dev import *
