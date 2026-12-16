"""Сквозной тест основного сценария без браузера.

Живой Django-сервер (`live_server`) + stdlib urllib с cookie jar: повторяет
запросы, которые делает SPA, — регистрация, профиль и часовой пояс, питомец,
медкарта, история, публичный паспорт (HTML, QR, PDF), перевыпуск ссылки.
"""

import json
import uuid
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

import pytest

pytestmark = pytest.mark.django_db(transaction=True)

PUBLIC_PASSPORT_HEADERS = {
    "x-robots-tag": "noindex, nofollow",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


class Reply:
    def __init__(self, status: int, headers, body: bytes):
        self.status = status
        # заголовки HTTPMessage регистронезависимы, но для простоты — в нижнем регистре
        self.headers = {key.lower(): value for key, value in headers.items()}
        self.content = body

    def json(self):
        return json.loads(self.content.decode("utf-8"))


class Browser:
    """Минимальный клиент с cookie jar и CSRF-токеном из cookie."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.jar = CookieJar()
        # ProxyHandler({}) — чтобы локальные запросы не ушли через системный прокси
        self.opener = build_opener(
            ProxyHandler({}),
            HTTPCookieProcessor(self.jar),
        )

    def csrf_token(self) -> str:
        for cookie in self.jar:
            if cookie.name == "csrftoken":
                return cookie.value
        return ""

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body=None,
        headers=None,
        csrf: bool = True,
    ) -> Reply:
        request_headers = {"Accept": "application/json", **(headers or {})}
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if csrf and method not in ("GET", "HEAD", "OPTIONS"):
            token = self.csrf_token()
            if token:
                request_headers["X-CSRFToken"] = token
        request = Request(
            urljoin(self.base_url + "/", path.lstrip("/")),
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with self.opener.open(request, timeout=10) as response:
                return Reply(response.status, response.headers, response.read())
        except HTTPError as error:
            return Reply(error.code, error.headers, error.read())


def assert_public_headers(reply: Reply):
    assert reply.status in (200, 429), reply.content[:300]
    for header, value in PUBLIC_PASSPORT_HEADERS.items():
        assert reply.headers.get(header) == value, header


def test_registration_to_public_passport_and_rotation(live_server, settings):
    settings.PASSPORT_RATE_LIMIT_IP = 100
    settings.PASSPORT_RATE_LIMIT_TOKEN = 100
    settings.PASSPORT_RATE_WINDOW = 60
    browser = Browser(live_server.url)

    # Главная страница отдаёт HTML и csrftoken (его же SPA шлёт в X-CSRFToken).
    page = browser.request("GET", "/user/", headers={"Accept": "text/html"})
    assert page.status == 200
    assert b"<html" in page.content
    assert browser.csrf_token()

    # Регистрация сразу логинит и сохраняет часовой пояс браузера.
    register = browser.request(
        "POST",
        "/user/auth/register",
        json_body={
            "username": "e2e_owner",
            "email": "e2e@example.com",
            "phone": "+7 900 123-45-67",
            "password": "Kot-Barsik-2026",
            "timezone": "Europe/Moscow",
        },
    )
    assert register.status == 201, register.content
    registered = register.json()
    assert registered["timezone"] == "Europe/Moscow"
    assert "password" not in registered
    # после входа Django перевыпускает CSRF-cookie, jar подхватывает новый токен
    assert browser.csrf_token()

    me = browser.request("GET", "/user/auth/me")
    assert me.status == 200
    assert me.json()["timezone"] == "Europe/Moscow"

    # Тихая автосинхронизация зоны браузера.
    synced = browser.request(
        "POST",
        "/user/auth/timezone",
        json_body={"timezone": "Asia/Yekaterinburg"},
    )
    assert synced.status == 200
    assert synced.json() == {"timezone": "Asia/Yekaterinburg"}
    assert browser.request("GET", "/user/auth/me").json()["timezone"] == (
        "Asia/Yekaterinburg"
    )

    # Редактирование профиля: имя владельца попадёт в публичный паспорт.
    profile = browser.request(
        "PUT",
        "/user/auth/me",
        json_body={
            "username": "e2e_owner",
            "email": "e2e@example.com",
            "phone": "+7 900 123-45-67",
            "first_name": "Иван",
            "last_name": "Петров",
            "timezone": "Europe/Moscow",
        },
    )
    assert profile.status == 200, profile.content
    assert profile.json()["timezone"] == "Europe/Moscow"
    assert profile.json()["first_name"] == "Иван"

    # Питомец и медкарта.
    pet_response = browser.request(
        "POST",
        "/user/",
        json_body={
            "name": "Барсик",
            "species": "Кот",
            "breed": "Британский",
            "birth_date": "2022-04-12",
        },
    )
    assert pet_response.status == 201, pet_response.content
    pet = pet_response.json()
    pet_id = pet["id"]
    token = pet["public_token"]
    uuid.UUID(token)

    card_response = browser.request(
        "POST",
        f"/user/med_card/{pet_id}",
        json_body={
            "weight": "6.80",
            "allergies": "Курица",
            "chronic_conditions": "Хронический гастрит",
            "notes": "Личная заметка владельца",
        },
    )
    assert card_response.status == 201, card_response.content

    # Визит, препарат и профилактика (done=True) + скрытое напоминание (done=False).
    visit = browser.request(
        "POST",
        f"/user/history/{pet_id}",
        json_body={
            "type": "Визит к ветеринару",
            "title": "Осмотр уха",
            "date": "2026-12-10",
            "time": "10:30",
            "clinic": "Ветклиника «Зелёный кот»",
            "doctor": "Анна Смирнова",
            "note": "Питомец чешет правое ухо.",
            "vet_conclusion": "Взяли соскоб, назначили капли.",
            "next_date": "2027-01-10",
            "done": True,
        },
    )
    assert visit.status == 201, visit.content
    medication = browser.request(
        "POST",
        f"/user/history/{pet_id}",
        json_body={
            "type": "Препарат",
            "title": "Капли для ушей",
            "date": "2026-12-10",
            "dosage": "2 капли 2 раза в день",
            "note": "Отит наружного уха.",
            "vet_conclusion": "Стало заметно лучше.",
            "done": True,
        },
    )
    assert medication.status == 201, medication.content
    prevention = browser.request(
        "POST",
        f"/user/history/{pet_id}",
        json_body={
            "type": "Вакцинация",
            "title": "Комплексная вакцинация",
            "date": "2026-11-01",
            "note": "Перенесена хорошо.",
            "next_date": "2027-11-01",
            "done": True,
        },
    )
    assert prevention.status == 201, prevention.content
    hidden = browser.request(
        "POST",
        f"/user/history/{pet_id}",
        json_body={
            "type": "Визит к ветеринару",
            "title": "Скрытое напоминание",
            "date": "2027-01-01",
            "note": "Не показывать публично.",
            "done": False,
        },
    )
    assert hidden.status == 201, hidden.content

    # Публичный паспорт: HTML, QR и PDF без входа.
    passport = browser.request(
        "GET",
        f"/user/p/{token}",
        headers={"Accept": "text/html"},
    )
    assert passport.status == 200
    assert_public_headers(passport)
    html = passport.content.decode("utf-8")
    for expected in (
        "Барсик",
        "Иван Петров",
        "+7 900 123-45-67",
        "Курица",
        "Хронический гастрит",
        "Осмотр уха",
        "Взяли соскоб, назначили капли.",
        "Капли для ушей",
        "2 капли 2 раза в день",
        "Комплексная вакцинация",
        f"/user/p/{token}/passport.pdf",
    ):
        assert expected in html, expected
    for secret in (
        "e2e@example.com",
        "Личная заметка владельца",
        "Скрытое напоминание",
        "Не показывать публично.",
        "Kot-Barsik-2026",
    ):
        assert secret not in html, secret

    qr = browser.request("GET", f"/user/p/{token}/qr.svg")
    assert qr.status == 200
    assert qr.headers.get("content-type", "").startswith("image/svg+xml")
    assert b"<svg" in qr.content
    assert_public_headers(qr)

    pdf = browser.request("GET", f"/user/p/{token}/passport.pdf")
    assert pdf.status == 200
    assert pdf.headers.get("content-type") == "application/pdf"
    assert (
        pdf.headers.get("content-disposition")
        == 'attachment; filename="pet-passport.pdf"'
    )
    assert pdf.content.startswith(b"%PDF")
    assert pdf.content.rstrip().endswith(b"%%EOF")
    assert_public_headers(pdf)

    # Перевыпуск ссылки: без CSRF нельзя, с CSRF — старые ссылки гаснут.
    no_csrf = browser.request(
        "POST",
        f"/user/pet_passport/{pet_id}/rotate",
        csrf=False,
    )
    assert no_csrf.status == 403
    assert browser.request("GET", f"/user/p/{token}").status == 200

    rotate = browser.request("POST", f"/user/pet_passport/{pet_id}/rotate")
    assert rotate.status == 200, rotate.content
    rotated = rotate.json()
    new_token = rotated["public_token"]
    uuid.UUID(new_token)
    assert new_token != token
    assert rotated["name"] == "Барсик"

    for suffix in ("", "/qr.svg", "/passport.pdf"):
        old = browser.request("GET", f"/user/p/{token}{suffix}")
        assert old.status == 404, f"старая ссылка {suffix!r} должна гаснуть"
        fresh = browser.request("GET", f"/user/p/{new_token}{suffix}")
        assert fresh.status == 200, f"новая ссылка {suffix!r} должна работать"
        assert_public_headers(fresh)
