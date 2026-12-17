"""Настройки Django-проекта"""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv()

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get("SECRET_KEY", "fake")

# Кнопка «Вход для жюри» хакатона (по паролю из JUDGE_LOGIN_PASSWORD, с правами
# админа); 0 — выключить
JUDGE_LOGIN_ENABLED = os.environ.get("JUDGE_LOGIN_ENABLED", "1") != "0"
# Пароль жюри берётся только из окружения и в коде не хранится; пусто — вход закрыт
JUDGE_LOGIN_PASSWORD = os.environ.get("JUDGE_LOGIN_PASSWORD", "")

# Задан FQDN — Prod за nginx по HTTPS (flag Secure у cookie обязателен).
# Не задан — локальный запуск по HTTP: с Secure-флагом браузер
# отбрасывает sessionid/csrftoken и сразу после логина приходит 401.
HTTPS = bool(os.environ.get("FQDN"))

CSRF_TRUSTED_ORIGINS = [f"https://{os.environ.get('FQDN')}"] if HTTPS else []
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get("DEBUG", "true").lower() in ["true", "1", "yes"]

ALLOWED_HOSTS = (
    os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").replace(" ", "").split(",")
)


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "main_api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "backend.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": ["templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "backend.wsgi.application"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "django_db"),
        "USER": os.environ.get("DB_USER", "user_db"),
        "PASSWORD": os.environ.get("DB_PASSWORD", "fake"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}


# Кэш лимитов публичного паспорта и счётчик запросов должен быть общим для
# всех gunicorn-воркеров, поэтому файловый кэш на диске, а не локальная память.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": os.environ.get("CACHE_DIR", str(BASE_DIR / "cache")),
        "OPTIONS": {"MAX_ENTRIES": 10000},
    }
}

# Лимиты запросов к публичному паспорту (HTML, QR, PDF) на IP и на токен.
PASSPORT_RATE_LIMIT_IP = int(os.environ.get("PASSPORT_RATE_LIMIT_IP", "60"))
PASSPORT_RATE_LIMIT_TOKEN = int(os.environ.get("PASSPORT_RATE_LIMIT_TOKEN", "30"))
PASSPORT_RATE_WINDOW = int(os.environ.get("PASSPORT_RATE_WINDOW", "60"))


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


LANGUAGE_CODE = "ru"

# Языки интерфейса. Русский — исходный: строки в коде написаны по-русски,
# английский перевод лежит в main_app/locale/en/LC_MESSAGES/django.po.
LANGUAGES = [
    ("ru", "Русский"),
    ("en", "English"),
]

LOCALE_PATHS = [BASE_DIR / "locale"]

# Cookie с выбранным языком читает LocaleMiddleware; переключатель в шапке
# сайта обновляет и её, и поле User.language (нужно для push-рассылки).
LANGUAGE_COOKIE_AGE = 60 * 60 * 24 * 365

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


STATIC_URL = "static/"

STATICFILES_DIRS = [BASE_DIR / "static"]

STATIC_ROOT = BASE_DIR / "staticfiles"

# В проде (DEBUG=False) имена статики получают хеш (app.<hash>.js):
# nginx кеширует такие файлы навсегда, а после деплоя браузер сразу
# получает новую версию. В DEBUG (тесты, локальная разработка) Django
# отдаёт обычные имена и манифест не нужен.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
        ),
    },
}

# Загруженные файлы (фото питомцев).
# С начальным слэшем: иначе photo.url получается относительным
# («media/...») и браузер на /user/ склеивает его в /user/media/..., 404.
MEDIA_URL = "/media/"

MEDIA_ROOT = BASE_DIR / "media"


MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}

AUTH_USER_MODEL = "main_api.User"


# Web push. Ключи создаёт команда: python manage.py generate_vapid_keys
# Без ключей push выключен: кнопка подписки в интерфейсе не показывается.
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
# Контакт для push-сервисов браузеров на случай проблем с рассылкой
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com")
