"""Тесты production-настроек статики и деплоя.

Проверяют, что:
- в проде статика собирается с хешами в именах и эти имена совпадают с
  регулярным выражением nginx для «вечного» кеша;
- nginx сжимает статику/JSON и не кеширует нехешированные файлы;
- все сервисы compose перезапускаются после падения/перезагрузки.
"""

import json
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import Client, override_settings

REPO = Path(__file__).resolve().parents[2]
NGINX_DIR = REPO / "nginx"
COMPOSE_FILE = REPO / "docker-compose.yml"

NGINX_CONFIGS = ("default.conf.template", "local.conf")


def nginx_hashed_location(config_name):
    """Возвращает (regex из location, тело location) для хешированной статики."""
    text = (NGINX_DIR / config_name).read_text(encoding="utf-8")
    match = re.search(
        r'location ~ "([^"]+)"\s*\{(?P<body>[^}]*)\}',
        text,
        re.DOTALL,
    )
    assert match, f"в {config_name} нет location с regex для хешированной статики"
    return re.compile(match.group(1)), match.group("body")


@pytest.mark.parametrize("config_name", NGINX_CONFIGS)
def test_nginx_compresses_static_and_json(config_name):
    text = (NGINX_DIR / config_name).read_text(encoding="utf-8")

    for directive in (
        "gzip on;",
        "gzip_vary on;",
        "gzip_proxied any;",
        "gzip_comp_level 5;",
        "gzip_min_length 1024;",
    ):
        assert directive in text

    for mime_type in (
        "text/css",
        "application/javascript",
        "application/json",
        "application/manifest+json",
        "image/svg+xml",
    ):
        assert mime_type in text


@pytest.mark.parametrize("config_name", NGINX_CONFIGS)
def test_nginx_caches_only_hashed_static_forever(config_name):
    regex, location_body = nginx_hashed_location(config_name)

    assert "max-age=31536000" in location_body
    assert "immutable" in location_body
    assert "alias /var/www/static/$1;" in location_body

    for hashed_name in (
        "/static/js/app.0123456789ab.js",
        "/static/css/styles.0123456789ab.css",
        "/static/manifest.0123456789ab.json",
    ):
        assert regex.match(hashed_name), hashed_name

    # Нехешированные файлы должны сверяться с сервером, иначе после деплоя
    # браузер может неделю использовать старую версию.
    assert not regex.match("/static/js/app.js")
    assert not regex.match("/static/img/logo.jpeg")

    text = (NGINX_DIR / config_name).read_text(encoding="utf-8")
    plain_location = re.search(
        r"location /static/ \{(?P<body>[^}]*)\}", text, re.DOTALL
    )
    assert plain_location
    assert "no-cache" in plain_location.group("body")


def test_production_static_urls_are_hashed_and_match_nginx_cache(tmp_path):
    """collectstatic с ManifestStaticFilesStorage -> хеши -> regex nginx."""
    static_root = tmp_path / "staticfiles"
    storages = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": (
                "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
            )
        },
    }
    with override_settings(
        DEBUG=False,
        STATIC_ROOT=str(static_root),
        STORAGES=storages,
    ):
        call_command("collectstatic", interactive=False, verbosity=0)

        manifest = json.loads(
            (static_root / "staticfiles.json").read_text(encoding="utf-8")
        )
        paths = manifest["paths"]
        assert re.fullmatch(r"js/app\.[0-9a-f]{12}\.js", paths["js/app.js"])
        assert re.fullmatch(
            r"css/styles\.[0-9a-f]{12}\.css", paths["css/styles.css"]
        )

        html = Client().get("/user/", HTTP_ACCEPT="text/html").content.decode()
        assert re.search(r"/static/js/app\.[0-9a-f]{12}\.js", html)
        assert re.search(r"/static/css/styles\.[0-9a-f]{12}\.css", html)
        assert re.search(r"/static/manifest\.[0-9a-f]{12}\.json", html)

        regex, _ = nginx_hashed_location("default.conf.template")
        for original, hashed in paths.items():
            assert regex.match(f"/static/{hashed}"), (
                f"{original} -> {hashed} не попадёт под immutable-кеш nginx"
            )


def test_service_worker_is_not_cached(client):
    response = client.get("/user/sw.js")

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-cache"
    assert "/static/img/logo." in response.content.decode()


@pytest.mark.parametrize("service", ("server", "db", "nginx"))
def test_compose_restarts_every_service(service):
    lines = COMPOSE_FILE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {service}:")

    body = []
    for line in lines[start + 1 :]:
        # следующий сервис верхнего уровня начинается с двух пробелов
        if line.startswith("  ") and not line.startswith("    "):
            break
        body.append(line)

    assert any(line.strip() == "restart: unless-stopped" for line in body)
