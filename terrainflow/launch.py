"""Локальный запуск: обновить базу, поднять сервер, открыть браузер."""

import os
import threading
import webbrowser

HOST = "127.0.0.1"
PORT = int(os.environ.get("TERRAINFLOW_PORT", "8000"))


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "terrainflow.settings")

    import django
    from django.core.management import call_command
    from waitress import serve

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)

    from terrainflow.wsgi import application

    url = f"http://{HOST}:{PORT}/"
    if os.environ.get("TERRAINFLOW_NO_BROWSER") != "1":
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    print(f"TerrainFlow работает на {url}. Остановить: Ctrl+C.")
    serve(application, host=HOST, port=PORT, threads=8)


if __name__ == "__main__":
    main()
