"""Общие фикстуры тестов main_api."""

import pytest
from django.conf import settings
from django.core.cache import cache
from django.utils import translation


@pytest.fixture(autouse=True)
def _clear_cache():
    """Лимиты публичного паспорта живут в общем FileBasedCache: чистим
    между тестами, чтобы счётчики не переходили из теста в тест.
    Заодно возвращаем язык по умолчанию: test Client оставляет язык запроса
    активным для следующих тестов."""
    cache.clear()
    translation.activate(settings.LANGUAGE_CODE)
    yield
    cache.clear()
    translation.activate(settings.LANGUAGE_CODE)
