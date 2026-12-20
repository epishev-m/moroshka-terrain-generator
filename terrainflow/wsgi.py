import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "terrainflow.settings")

application = get_wsgi_application()

from editor.calculation import reset_interrupted  # noqa: E402

reset_interrupted()
