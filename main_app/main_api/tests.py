"""Тесты API (main_api/views.py).

Запуск из папки main_app:  pytest
Тесты повторяют запросы, которые строит static/js/app.js: JSON в теле,
Accept: application/json, id записи в теле PUT и в ?id= у DELETE.
"""

import io
import json
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone as dt_timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import translation
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from PIL import Image

from main_api.management.commands import send_reminders as reminders
from main_api.models import (
    Food,
    History,
    MedCard,
    Pet,
    ReminderDispatch,
    Tamagochi,
    WeightEntry,
    validate_timezone,
)
from main_api.demo import seed_demo

pytestmark = pytest.mark.django_db

MAIN = "/user/"


# ---------- Вспомогательные классы и фикстуры ----------


class ApiClient:
    """Говорит с API так же, как app.js."""

    def __init__(self, client: Client):
        self.client = client

    def get(self, url):
        return self.client.get(url, HTTP_ACCEPT="application/json")

    def send(self, method, url, body=None):
        kwargs = {"HTTP_ACCEPT": "application/json"}
        if body is not None:
            kwargs["data"] = (
                body if isinstance(body, (str, bytes)) else json.dumps(body)
            )
            kwargs["content_type"] = "application/json"
        return getattr(self.client, method)(url, **kwargs)

    def post(self, url, body=None):
        return self.send("post", url, body)

    def put(self, url, body=None):
        return self.send("put", url, body)

    def delete(self, url):
        return self.send("delete", url)


@pytest.fixture
def owner():
    # без пароля: хеширование паролей в тестах только замедляет прогон
    return get_user_model().objects.create(username="owner", email="owner@example.com")


def logged_in(user) -> ApiClient:
    client = Client()
    client.force_login(user)
    return ApiClient(client)


@pytest.fixture
def api(owner):
    """Клиент, вошедший как владелец питомцев из фикстур."""
    return logged_in(owner)


@pytest.fixture
def anon():
    return ApiClient(Client())


@pytest.fixture
def stranger():
    return get_user_model().objects.create(
        username="stranger", email="stranger@example.com"
    )


@pytest.fixture
def pet(owner):
    return Pet.objects.create(
        owner=owner,
        name="Барсик",
        species="Кот",
        breed="Британский",
        birth_date=date(2022, 4, 12),
    )


@pytest.fixture
def other_pet(owner):
    return Pet.objects.create(owner=owner, name="Мия", species="Собака")


@pytest.fixture
def record(pet):
    return History.objects.create(
        pet=pet,
        type="Вакцинация",
        title="Плановая вакцинация",
        date=date(2026, 10, 17),
        vet_conclusion="Здоров",
        next_date=date(2027, 10, 17),
    )


@pytest.fixture
def food(pet):
    return Food.objects.create(pet=pet, name="Royal Canin", date=date(2026, 10, 17))


@pytest.fixture
def card(pet):
    return MedCard.objects.create(pet=pet, weight="4.80", allergies="Курица")


def history_url(pet_id):
    return reverse("history_point", args=[pet_id])


def food_url(pet_id):
    return reverse("food_point", args=[pet_id])


def card_url(pet_id):
    return reverse("med_card_point", args=[pet_id])


def weight_url(pet_id):
    return reverse("weight_point", args=[pet_id])


def history_body(pet, **overrides):
    body = {
        "pet": pet.id,
        "type": "Обработка",
        "title": "Таблетка",
        "date": "2026-10-17",
        "time": "09:30",
        "next_date": None,
        "done": False,
    }
    return {**body, **overrides}


def food_body(pet, **overrides):
    body = {
        "pet": pet.id,
        "name": "Monge",
        "date": "2026-10-17",
        "status": "Не подошло",
        "note": "x",
    }
    return {**body, **overrides}


# ---------- Маршруты ----------


def test_routes_are_mounted_under_user_prefix(pet):
    assert reverse("main") == MAIN
    assert history_url(pet.id) == f"/user/history/{pet.id}"
    assert food_url(pet.id) == f"/user/food/{pet.id}"
    assert card_url(pet.id) == f"/user/med_card/{pet.id}"
    assert weight_url(pet.id) == f"/user/weight/{pet.id}"
    assert reverse("pet_passport", args=[pet.public_token]) == (
        f"/user/p/{pet.public_token}"
    )
    assert reverse("pet_passport_qr", args=[pet.public_token]) == (
        f"/user/p/{pet.public_token}/qr.svg"
    )
    assert reverse("pet_passport_pdf", args=[pet.public_token]) == (
        f"/user/p/{pet.public_token}/passport.pdf"
    )
    assert reverse("pet_passport_rotate", args=[pet.id]) == (
        f"/user/pet_passport/{pet.id}/rotate"
    )
    assert reverse("timezone") == "/user/auth/timezone"


def test_healthcheck(client):
    assert client.get(reverse("test")).status_code == 200


# ---------- Главная страница и питомцы ----------


class TestMain:
    def test_browser_gets_html_and_csrf_cookie(self, client):
        response = client.get(MAIN, HTTP_ACCEPT="text/html")
        assert response.status_code == 200
        assert b"<html" in response.content
        assert "csrftoken" in response.cookies

    def test_fetch_gets_json_list(self, api, pet, other_pet):
        response = api.get(MAIN)
        assert response.status_code == 200
        assert [p["name"] for p in response.json()] == ["Барсик", "Мия"]

    def test_pet_json_shape(self, api, pet):
        assert api.get(MAIN).json()[0] == {
            "id": pet.id,
            "name": "Барсик",
            "species": "Кот",
            "breed": "Британский",
            "birth_date": "2022-04-12",
            "photo": None,
            "public_token": str(pet.public_token),
        }

    def test_empty_list(self, api):
        assert api.get(MAIN).json() == []

    def test_create_pet_uses_current_user(self, api, owner):
        response = api.post(
            MAIN,
            {"name": " Рекс ", "species": "Собака", "breed": "", "birth_date": None},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Рекс" and data["birth_date"] is None
        assert Pet.objects.get(pk=data["id"]).owner == owner

    def test_create_pet_defaults_species(self, api):
        assert api.post(MAIN, {"name": "Рекс"}).json()["species"] == "Кот"

    @pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "   "}])
    def test_create_pet_requires_name(self, api, body):
        assert api.post(MAIN, body).status_code == 400
        assert Pet.objects.count() == 0

    @pytest.mark.parametrize("birth", ["2026-02-30", "вчера", "12.04.2022"])
    def test_create_pet_rejects_bad_date(self, api, birth):
        assert api.post(MAIN, {"name": "Рекс", "birth_date": birth}).status_code == 400

    def test_create_pet_rejects_invalid_json(self, api):
        assert api.post(MAIN, "{not json").status_code == 400

    def test_create_pet_rejects_too_long_name(self, api):
        assert api.post(MAIN, {"name": "я" * 101}).status_code == 400

    def test_update_pet(self, api, pet):
        response = api.put(
            MAIN,
            {
                "id": pet.id,
                "name": "Барсик",
                "species": "Кот",
                "breed": "Шотландский",
                "birth_date": None,
            },
        )
        assert response.status_code == 200
        pet.refresh_from_db()
        assert pet.breed == "Шотландский" and pet.birth_date is None
        assert Pet.objects.count() == 1

    def test_update_pet_not_found(self, api):
        assert api.put(MAIN, {"id": 9999, "name": "X"}).status_code == 404

    def test_update_pet_requires_name(self, api, pet):
        assert api.put(MAIN, {"id": pet.id, "name": ""}).status_code == 400
        pet.refresh_from_db()
        assert pet.name == "Барсик"

    def test_update_pet_bad_date_keeps_data(self, api, pet):
        assert (
            api.put(
                MAIN, {"id": pet.id, "name": "Новое", "birth_date": "2026-13-45"}
            ).status_code
            == 400
        )
        pet.refresh_from_db()
        assert pet.name == "Барсик"


def test_public_tokens_are_unique_and_stable(owner):
    first = Pet.objects.create(owner=owner, name="Первый")
    second = Pet.objects.create(owner=owner, name="Второй")
    token = first.public_token

    assert token and second.public_token and token != second.public_token
    first.name = "Новое имя"
    first.save()
    first.refresh_from_db()
    assert first.public_token == token


# ---------- История и напоминания ----------


class TestHistory:
    def test_list_ordered_by_date_and_time(self, api, pet):
        History.objects.create(pet=pet, title="поздно", date=date(2026, 1, 2))
        History.objects.create(pet=pet, title="рано", date=date(2026, 1, 1))
        titles = [r["title"] for r in api.get(history_url(pet.id)).json()]
        assert titles == ["рано", "поздно"]

    def test_list_only_own_pet(self, api, pet, other_pet, record):
        History.objects.create(pet=other_pet, title="чужая", date=date(2026, 1, 1))
        data = api.get(history_url(pet.id)).json()
        assert [r["id"] for r in data] == [record.id]

    def test_json_shape(self, api, pet, record):
        assert api.get(history_url(pet.id)).json()[0] == {
            "id": record.id,
            "pet": pet.id,
            "type": "Вакцинация",
            "title": "Плановая вакцинация",
            "date": "2026-10-17",
            "time": None,
            "clinic": "",
            "doctor": "",
            "dosage": "",
            "note": "",
            "vet_conclusion": "Здоров",
            "next_date": "2027-10-17",
            "done": False,
        }

    def test_unknown_pet_is_404(self, api):
        url = history_url(9999)
        assert api.get(url).status_code == 404
        assert api.post(url, {}).status_code == 404
        assert api.put(url, {}).status_code == 404
        assert api.delete(url).status_code == 404

    def test_create(self, api, pet):
        response = api.post(history_url(pet.id), history_body(pet))
        assert response.status_code == 201
        data = response.json()
        assert (
            data["time"] == "09:30:00"
            and data["pet"] == pet.id
            and data["done"] is False
        )
        assert History.objects.get(pk=data["id"]).type == "Обработка"

    def test_create_uses_pet_from_url_not_body(self, api, pet, other_pet):
        response = api.post(history_url(pet.id), history_body(other_pet))
        assert response.json()["pet"] == pet.id

    def test_create_defaults(self, api, pet):
        response = api.post(
            history_url(pet.id), {"title": "Без типа", "date": "2026-10-17"}
        )
        assert response.status_code == 201
        assert response.json()["type"] == "Другое" and response.json()["done"] is False

    def test_create_structured_medical_fields(self, api, pet):
        response = api.post(
            history_url(pet.id),
            history_body(
                pet,
                type="Визит к ветеринару",
                title="Осмотр",
                clinic="Ветклиника «Зелёный кот»",
                doctor="Анна Смирнова",
                dosage="",
                note="Чешется ухо",
                vet_conclusion="Взяли соскоб, назначили капли",
            ),
        )
        assert response.status_code == 201
        data = response.json()
        assert data["clinic"] == "Ветклиника «Зелёный кот»"
        assert data["doctor"] == "Анна Смирнова"
        assert data["note"] == "Чешется ухо"
        assert data["vet_conclusion"] == "Взяли соскоб, назначили капли"

    def test_create_strips_structured_medical_fields(self, api, pet):
        response = api.post(
            history_url(pet.id),
            history_body(
                pet,
                type="Визит к ветеринару",
                title="Осмотр",
                clinic="  Ветклиника  ",
                doctor="  Анна Смирнова  ",
                dosage="  2 капли  ",
            ),
        )

        assert response.status_code == 201
        data = response.json()
        assert data["clinic"] == "Ветклиника"
        assert data["doctor"] == "Анна Смирнова"
        assert data["dosage"] == "2 капли"

    @pytest.mark.parametrize(
        "field,length",
        [("clinic", 201), ("doctor", 151), ("dosage", 201)],
    )
    def test_create_rejects_too_long_structured_fields(self, api, pet, field, length):
        response = api.post(
            history_url(pet.id),
            history_body(pet, **{field: "x" * length}),
        )

        assert response.status_code == 400
        assert History.objects.count() == 0

    def test_update_structured_medical_fields(self, api, pet, record):
        response = api.put(
            history_url(pet.id),
            {
                "id": record.id,
                "type": "Препарат",
                "title": "Капли",
                "date": "2026-10-17",
                "clinic": "",
                "doctor": "",
                "dosage": "2 капли 2 раза в день",
                "note": "Отит",
                "vet_conclusion": "Стало лучше",
                "done": True,
            },
        )
        assert response.status_code == 200
        record.refresh_from_db()
        assert record.type == "Препарат"
        assert record.dosage == "2 капли 2 раза в день"
        assert record.note == "Отит"
        assert record.vet_conclusion == "Стало лучше"

    def test_create_health_record_done(self, api, pet):
        assert (
            api.post(history_url(pet.id), history_body(pet, done=True)).json()["done"]
            is True
        )

    @pytest.mark.parametrize(
        "overrides",
        [
            {"title": ""},
            {"title": "  "},
            {"date": ""},
            {"date": None},
            {"date": "2026-02-30"},
            {"date": "завтра"},
            {"time": "25:99"},
            {"time": "утром"},
            {"next_date": "2026-02-30"},
            {"type": "Процедура"},
        ],
    )
    def test_create_rejects_invalid(self, api, pet, overrides):
        response = api.post(history_url(pet.id), history_body(pet, **overrides))
        assert response.status_code == 400
        assert History.objects.count() == 0

    def test_create_rejects_invalid_json(self, api, pet):
        assert api.post(history_url(pet.id), "{").status_code == 400

    def test_every_type_from_model_choices_is_accepted(self, api, pet):
        for value, _ in History.TYPE_CHOICES:
            response = api.post(history_url(pet.id), history_body(pet, type=value))
            assert response.status_code == 201, value

    def test_toggle_done_keeps_hidden_fields(self, api, pet, record):
        body = {
            "id": record.id,
            "pet": pet.id,
            "type": "Вакцинация",
            "title": "Плановая вакцинация",
            "date": "2026-10-17",
            "time": "",
            "note": "",
            "vet_conclusion": "Здоров",
            "next_date": "2027-10-17",
            "done": True,
        }
        assert api.put(history_url(pet.id), body).status_code == 200
        record.refresh_from_db()
        assert record.done is True
        assert record.vet_conclusion == "Здоров" and record.next_date == date(
            2027, 10, 17
        )

    def test_update_keeps_vet_conclusion_when_empty(self, api, pet, record):
        api.put(
            history_url(pet.id),
            {"id": record.id, "title": "Т", "date": "2026-10-17", "vet_conclusion": ""},
        )
        record.refresh_from_db()
        assert record.vet_conclusion == "Здоров"

    def test_update_changes_fields(self, api, pet, record):
        response = api.put(
            history_url(pet.id),
            {
                "id": record.id,
                "type": "Измерение",
                "title": "Вес",
                "date": "2026-11-01",
                "time": "08:15",
                "note": "4,9 кг",
                "done": True,
            },
        )
        assert response.status_code == 200
        record.refresh_from_db()
        assert (record.type, record.title, record.note) == (
            "Измерение",
            "Вес",
            "4,9 кг",
        )
        assert record.time.strftime("%H:%M") == "08:15"

    def test_update_clears_time(self, api, pet):
        record = History.objects.create(
            pet=pet, title="Т", date=date(2026, 1, 1), time="10:00"
        )
        api.put(
            history_url(pet.id),
            {"id": record.id, "title": "Т", "date": "2026-01-01", "time": ""},
        )
        record.refresh_from_db()
        assert record.time is None

    def test_update_foreign_record_is_404(self, api, other_pet, record):
        body = {"id": record.id, "title": "Т", "date": "2026-10-17"}
        assert api.put(history_url(other_pet.id), body).status_code == 404

    def test_update_unknown_record_is_404(self, api, pet):
        body = {"id": 9999, "title": "Т", "date": "2026-10-17"}
        assert api.put(history_url(pet.id), body).status_code == 404

    @pytest.mark.parametrize(
        "overrides",
        [
            {"title": ""},
            {"date": ""},
            {"date": "2026-02-30"},
            {"time": "99:99"},
            {"type": "Процедура"},
        ],
    )
    def test_update_rejects_invalid_and_does_not_change(
        self, api, pet, record, overrides
    ):
        body = {"id": record.id, "title": "Новое", "date": "2026-10-17", **overrides}
        assert api.put(history_url(pet.id), body).status_code == 400
        record.refresh_from_db()
        assert record.title == "Плановая вакцинация"

    def test_delete(self, api, pet, record):
        assert api.delete(f"{history_url(pet.id)}?id={record.id}").status_code == 204
        assert not History.objects.filter(pk=record.id).exists()

    def test_delete_requires_id(self, api, pet, record):
        assert api.delete(history_url(pet.id)).status_code == 400
        assert History.objects.filter(pk=record.id).exists()

    def test_delete_foreign_record_is_404(self, api, other_pet, record):
        assert (
            api.delete(f"{history_url(other_pet.id)}?id={record.id}").status_code == 404
        )
        assert History.objects.filter(pk=record.id).exists()

    def test_delete_unknown_record_is_404(self, api, pet):
        assert api.delete(f"{history_url(pet.id)}?id=9999").status_code == 404

    def test_delete_with_garbage_id_is_not_500(self, api, pet):
        assert api.delete(f"{history_url(pet.id)}?id=abc").status_code in (400, 404)


# ---------- Публичный QR-паспорт ----------

PUBLIC_PASSPORT_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def assert_public_passport_headers(response):
    for header, value in PUBLIC_PASSPORT_HEADERS.items():
        assert response[header] == value, f"заголовок {header}"


class TestPetPassport:
    @pytest.fixture
    def medical_history(self, pet):
        visit = History.objects.create(
            pet=pet,
            type="Визит к ветеринару",
            title="Осмотр уха",
            date=date(2026, 11, 5),
            clinic="Ветклиника «Зелёный кот»",
            doctor="Анна Смирнова",
            note="Питомец чешет правое ухо.",
            vet_conclusion="Взяли соскоб, назначили капли.",
            next_date=date(2026, 12, 5),
            done=True,
        )
        medicine = History.objects.create(
            pet=pet,
            type="Препарат",
            title="Капли для ушей",
            date=date(2026, 11, 5),
            dosage="2 капли 2 раза в день",
            note="Отит наружного уха.",
            vet_conclusion="Стало заметно лучше.",
            done=True,
        )
        hidden = History.objects.create(
            pet=pet,
            type="Визит к ветеринару",
            title="Скрытое напоминание",
            date=date(2027, 1, 1),
            done=False,
        )
        return visit, medicine, hidden

    def test_public_page_shows_safe_medical_data(
        self, client, pet, card, medical_history
    ):
        owner = pet.owner
        owner.first_name = "Иван"
        owner.last_name = "Петров"
        owner.phone = "+7 999 123-45-67"
        owner.save()
        card.chronic_conditions = "Хронический гастрит"
        card.notes = "Личная заметка владельца"
        card.save()

        url = reverse("pet_passport", args=[pet.public_token])
        response = client.get(url)

        assert response.status_code == 200
        html = response.content.decode()
        assert "Барсик" in html
        assert "Ветклиника «Зелёный кот»" in html
        assert "Анна Смирнова" in html
        assert "Питомец чешет правое ухо." in html
        assert "Взяли соскоб, назначили капли." in html
        assert "Капли для ушей" in html
        assert "2 капли 2 раза в день" in html
        assert "Курица" in html
        assert "Хронический гастрит" in html
        assert "Личная заметка владельца" not in html
        assert "Иван Петров" in html
        assert "+7 999 123-45-67" in html
        assert "Скрытое напоминание" not in html
        assert "owner@example.com" not in html
        assert "<svg" in html
        assert "noindex" in html
        assert_public_passport_headers(response)

    def test_public_page_without_medcard(self, client, pet):
        response = client.get(reverse("pet_passport", args=[pet.public_token]))
        html = response.content.decode()
        assert response.status_code == 200
        assert "не указаны" in html
        assert "Телефон не указан." in html
        assert "Пока нет записей о визитах." in html
        assert "Пока нет записей о препаратах." in html
        assert "Пока нет записей о вакцинациях и обработках." in html

    def test_unknown_token_is_404(self, client):
        url = reverse("pet_passport", args=[uuid.uuid4()])
        assert client.get(url).status_code == 404

    def test_qr_endpoint_returns_svg(self, client, pet):
        response = client.get(reverse("pet_passport_qr", args=[pet.public_token]))
        assert response.status_code == 200
        assert response["Content-Type"].startswith("image/svg+xml")
        assert b"<svg" in response.content
        assert b"viewBox=" in response.content
        assert b"shape-rendering=\"crispEdges\"" in response.content
        assert_public_passport_headers(response)

    def test_qr_unknown_token_is_404(self, client):
        url = reverse("pet_passport_qr", args=[uuid.uuid4()])
        assert client.get(url).status_code == 404

    def test_pdf_endpoint_returns_pdf(self, client, pet, card, medical_history):
        response = client.get(reverse("pet_passport_pdf", args=[pet.public_token]))

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert (
            response["Content-Disposition"]
            == 'attachment; filename="pet-passport.pdf"'
        )
        assert_public_passport_headers(response)
        assert response.content.startswith(b"%PDF")
        assert response.content.rstrip().endswith(b"%%EOF")

    def test_pdf_without_medcard_is_valid(self, client, pet):
        response = client.get(reverse("pet_passport_pdf", args=[pet.public_token]))
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")

    def test_pdf_unknown_token_is_404(self, client):
        url = reverse("pet_passport_pdf", args=[uuid.uuid4()])
        assert client.get(url).status_code == 404

    def test_pdf_uses_same_safe_data_as_html(
        self, client, pet, card, medical_history, monkeypatch
    ):
        owner = pet.owner
        owner.first_name = "Иван"
        owner.last_name = "Петров"
        owner.phone = "+7 999 123-45-67"
        owner.save()
        card.chronic_conditions = "Хронический гастрит"
        card.notes = "Личная заметка владельца"
        card.save()
        captured = {}

        def fake_build(**kwargs):
            captured.update(kwargs)
            return b"%PDF-fake"

        monkeypatch.setattr("main_api.views.build_passport_pdf", fake_build)
        response = client.get(reverse("pet_passport_pdf", args=[pet.public_token]))

        assert response.status_code == 200
        assert response.content == b"%PDF-fake"
        assert captured["owner_name"] == "Иван Петров"
        assert captured["species_label"] == "Кот"
        assert str(captured["medcard"].weight) == "4.80"
        assert captured["medcard"].allergies == "Курица"
        assert [visit.title for visit in captured["visits"]] == ["Осмотр уха"]
        assert [item.title for item in captured["medications"]] == ["Капли для ушей"]
        assert list(captured["prevention"]) == []
        assert all(
            record.done
            for record in (
                list(captured["visits"])
                + list(captured["medications"])
                + list(captured["prevention"])
            )
        )
        assert captured["public_url"] == (
            f"http://testserver/user/p/{pet.public_token}"
        )

    def test_english_pdf_passes_english_labels(
        self, pet, medical_history, monkeypatch
    ):
        captured = {}

        def fake_build(**kwargs):
            captured.update(kwargs)
            return b"%PDF-fake"

        monkeypatch.setattr("main_api.views.build_passport_pdf", fake_build)
        response = Client(HTTP_ACCEPT_LANGUAGE="en").get(
            reverse("pet_passport_pdf", args=[pet.public_token])
        )

        assert response.status_code == 200
        assert captured["species_label"] == "Cat"

    def test_english_passport(self, client, pet, medical_history):
        response = Client(HTTP_ACCEPT_LANGUAGE="en").get(
            reverse("pet_passport", args=[pet.public_token])
        )
        html = response.content.decode()
        assert "Pet passport" in html
        assert "Owner contact" in html
        assert "Vet visits" in html
        assert "Medications" in html
        assert "Vaccinations and parasite treatments" in html
        assert "Cat" in html

    def test_public_page_shows_prevention(self, client, pet):
        History.objects.create(
            pet=pet,
            type="Вакцинация",
            title="Прививка от бешенства",
            date=date(2026, 4, 1),
            note="Плановая вакцинация.",
            vet_conclusion="Перенесла хорошо.",
            next_date=date(2027, 4, 1),
            done=True,
        )
        History.objects.create(
            pet=pet,
            type="Обработка",
            title="Обработка от клещей",
            date=date(2026, 5, 1),
            done=True,
        )

        response = client.get(reverse("pet_passport", args=[pet.public_token]))
        html = response.content.decode()

        assert "Вакцинации и обработки" in html
        assert "Прививка от бешенства" in html
        assert "Плановая вакцинация." in html
        assert "Перенесла хорошо." in html
        assert "01.04.2027" in html
        assert "Обработка от клещей" in html

    def test_public_page_limits_records_and_keeps_newest(self, client, pet):
        for index in range(8):
            History.objects.create(
                pet=pet,
                type="Визит к ветеринару",
                title=f"Визит {index + 1}",
                date=date(2026, 1, 1) + timedelta(days=index),
                done=True,
            )
        for index in range(12):
            History.objects.create(
                pet=pet,
                type="Препарат",
                title=f"Препарат {index + 1}",
                date=date(2026, 2, 1) + timedelta(days=index),
                done=True,
            )
        for index in range(8):
            History.objects.create(
                pet=pet,
                type="Вакцинация",
                title=f"Прививка {index + 1}",
                date=date(2026, 3, 1) + timedelta(days=index),
                done=True,
            )

        response = client.get(reverse("pet_passport", args=[pet.public_token]))
        html = response.content.decode()

        assert (
            "<strong>Визит 8</strong>" in html
            and html.index("<strong>Визит 8</strong>")
            < html.index("<strong>Визит 7</strong>")
        )
        assert "<strong>Визит 3</strong>" in html
        assert "<strong>Визит 2</strong>" not in html
        assert "<strong>Визит 1</strong>" not in html
        assert "<strong>Препарат 12</strong>" in html
        assert "<strong>Препарат 3</strong>" in html
        assert "<strong>Препарат 2</strong>" not in html
        assert "<strong>Препарат 1</strong>" not in html
        assert "<strong>Прививка 8</strong>" in html
        assert "<strong>Прививка 3</strong>" in html
        assert "<strong>Прививка 2</strong>" not in html
        assert "<strong>Прививка 1</strong>" not in html

    def test_public_page_escapes_medical_text(self, client, pet):
        History.objects.create(
            pet=pet,
            type="Визит к ветеринару",
            title="<script>alert(1)</script>",
            date=date(2026, 7, 1),
            note="<b>важное</b>",
            done=True,
        )

        response = client.get(reverse("pet_passport", args=[pet.public_token]))
        html = response.content.decode()

        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "<b>важное</b>" not in html
        assert "&lt;b&gt;важное&lt;/b&gt;" in html

    def test_malformed_token_is_404(self, client):
        assert client.get("/user/p/not-a-uuid").status_code == 404


def passport_pdf_url(token):
    return reverse("pet_passport_pdf", args=[token])


def passport_rotate_url(pet_id):
    return reverse("pet_passport_rotate", args=[pet_id])


class TestPetPassportSecurity:
    def test_rotate_requires_login(self, anon, pet):
        response = anon.post(passport_rotate_url(pet.id))
        assert response.status_code == 401

    def test_rotate_requires_csrf(self, owner, pet):
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        response = ApiClient(client).post(passport_rotate_url(pet.id))
        assert response.status_code == 403
        pet.refresh_from_db()
        assert pet.public_token

    def test_rotate_foreign_or_unknown_pet_is_404(self, api, pet, stranger, other_pet):
        assert api.post(passport_rotate_url(9999)).status_code == 404
        stranger_api = logged_in(stranger)
        assert stranger_api.post(passport_rotate_url(pet.id)).status_code == 404

    def test_rotate_only_allows_post(self, api, pet):
        assert api.get(passport_rotate_url(pet.id)).status_code == 405

    def test_rotate_invalidates_old_links_and_keeps_new_working(self, api, pet):
        old_token = str(pet.public_token)
        anonymous = Client()
        for url in (
            reverse("pet_passport", args=[old_token]),
            reverse("pet_passport_qr", args=[old_token]),
            passport_pdf_url(old_token),
        ):
            assert anonymous.get(url).status_code == 200

        response = api.post(passport_rotate_url(pet.id))

        assert response.status_code == 200
        data = response.json()
        pet.refresh_from_db()
        new_token = str(pet.public_token)
        assert new_token != old_token
        assert data["public_token"] == new_token
        assert data["name"] == pet.name

        for url in (
            reverse("pet_passport", args=[old_token]),
            reverse("pet_passport_qr", args=[old_token]),
            passport_pdf_url(old_token),
        ):
            assert anonymous.get(url).status_code == 404
        for url in (
            reverse("pet_passport", args=[new_token]),
            reverse("pet_passport_qr", args=[new_token]),
            passport_pdf_url(new_token),
        ):
            response = anonymous.get(url)
            assert response.status_code == 200
            assert_public_passport_headers(response)


class TestPetPassportRateLimit:
    def test_ip_limit_returns_429_with_security_headers(
        self, client, pet, settings
    ):
        settings.PASSPORT_RATE_LIMIT_IP = 2
        settings.PASSPORT_RATE_LIMIT_TOKEN = 100
        url = reverse("pet_passport", args=[pet.public_token])

        assert client.get(url).status_code == 200
        assert client.get(url).status_code == 200
        response = client.get(url)

        assert response.status_code == 429
        assert response.json()["detail"] == (
            "Слишком много запросов. Попробуйте позже."
        )
        assert int(response["Retry-After"]) >= 1
        assert_public_passport_headers(response)

    def test_ip_limit_is_shared_by_html_qr_and_pdf(self, client, pet, settings):
        settings.PASSPORT_RATE_LIMIT_IP = 2
        settings.PASSPORT_RATE_LIMIT_TOKEN = 100
        token = pet.public_token

        assert client.get(reverse("pet_passport", args=[token])).status_code == 200
        assert client.get(reverse("pet_passport_qr", args=[token])).status_code == 200
        assert client.get(passport_pdf_url(token)).status_code == 429

    def test_ip_from_x_real_ip_has_separate_bucket(self, client, pet, settings):
        settings.PASSPORT_RATE_LIMIT_IP = 1
        settings.PASSPORT_RATE_LIMIT_TOKEN = 100
        url = reverse("pet_passport", args=[pet.public_token])

        assert client.get(url, HTTP_X_REAL_IP="203.0.113.10").status_code == 200
        assert client.get(url, HTTP_X_REAL_IP="203.0.113.10").status_code == 429
        assert client.get(url, HTTP_X_REAL_IP="203.0.113.11").status_code == 200

    def test_token_limit_does_not_block_other_pets(self, client, pet, other_pet, settings):
        settings.PASSPORT_RATE_LIMIT_IP = 100
        settings.PASSPORT_RATE_LIMIT_TOKEN = 2
        token = pet.public_token

        assert client.get(reverse("pet_passport", args=[token])).status_code == 200
        assert client.get(reverse("pet_passport_qr", args=[token])).status_code == 200
        assert client.get(passport_pdf_url(token)).status_code == 429
        assert (
            client.get(
                reverse("pet_passport", args=[other_pet.public_token])
            ).status_code
            == 200
        )

    def test_limit_resets_after_window(self, client, pet, settings, monkeypatch):
        settings.PASSPORT_RATE_LIMIT_IP = 1
        settings.PASSPORT_RATE_LIMIT_TOKEN = 100
        settings.PASSPORT_RATE_WINDOW = 60
        url = reverse("pet_passport", args=[pet.public_token])
        clock = {"now": 1000.0}
        monkeypatch.setattr(
            "main_api.views.time",
            SimpleNamespace(time=lambda: clock["now"]),
        )

        assert client.get(url).status_code == 200
        assert client.get(url).status_code == 429
        clock["now"] += 61
        assert client.get(url).status_code == 200


# ---------- Питание ----------


class TestFood:
    def test_list_and_shape(self, api, pet, food):
        assert api.get(food_url(pet.id)).json() == [
            {
                "id": food.id,
                "pet": pet.id,
                "name": "Royal Canin",
                "date": "2026-10-17",
                "status": "Наблюдать",
                "note": "",
                "preference": "",
                "reaction": "",
            }
        ]

    def test_list_only_own_pet(self, api, pet, other_pet, food):
        Food.objects.create(pet=other_pet, name="чужой", date=date(2026, 1, 1))
        assert [f["id"] for f in api.get(food_url(pet.id)).json()] == [food.id]

    def test_list_ordered_by_date(self, api, pet):
        Food.objects.create(pet=pet, name="поздно", date=date(2026, 2, 1))
        Food.objects.create(pet=pet, name="рано", date=date(2026, 1, 1))
        assert [f["name"] for f in api.get(food_url(pet.id)).json()] == [
            "рано",
            "поздно",
        ]

    def test_unknown_pet_is_404(self, api):
        assert api.get(food_url(9999)).status_code == 404
        assert api.post(food_url(9999), {}).status_code == 404

    def test_create(self, api, pet):
        response = api.post(food_url(pet.id), food_body(pet))
        assert response.status_code == 201
        assert (
            response.json()["name"] == "Monge"
            and response.json()["status"] == "Не подошло"
        )

    def test_create_default_status(self, api, pet):
        body = food_body(pet)
        del body["status"]
        assert api.post(food_url(pet.id), body).json()["status"] == "Наблюдать"

    def test_create_requires_name_not_title(self, api, pet):
        """В интерфейсе поле называется title, но на сервер оно уходит как name."""
        assert (
            api.post(
                food_url(pet.id), {"title": "Monge", "date": "2026-10-17"}
            ).status_code
            == 400
        )

    @pytest.mark.parametrize(
        "overrides",
        [
            {"name": ""},
            {"name": " "},
            {"date": ""},
            {"date": "2026-02-30"},
            {"status": "Плохо"},
            {"preference": "Ничего"},
        ],
    )
    def test_create_rejects_invalid(self, api, pet, overrides):
        assert (
            api.post(food_url(pet.id), food_body(pet, **overrides)).status_code == 400
        )
        assert Food.objects.count() == 0

    def test_update(self, api, pet, food):
        assert (
            api.put(food_url(pet.id), food_body(pet, id=food.id, note="y")).status_code
            == 200
        )
        food.refresh_from_db()
        assert (food.name, food.note, food.status) == ("Monge", "y", "Не подошло")

    def test_update_rejects_invalid(self, api, pet, food):
        assert (
            api.put(
                food_url(pet.id), food_body(pet, id=food.id, status="Плохо")
            ).status_code
            == 400
        )
        food.refresh_from_db()
        assert food.name == "Royal Canin"

    def test_update_foreign_or_unknown_is_404(self, api, other_pet, food):
        assert (
            api.put(
                food_url(other_pet.id), food_body(other_pet, id=food.id)
            ).status_code
            == 404
        )
        assert (
            api.put(food_url(other_pet.id), food_body(other_pet, id=9999)).status_code
            == 404
        )

    def test_delete(self, api, pet, food):
        assert api.delete(f"{food_url(pet.id)}?id={food.id}").status_code == 204
        assert Food.objects.count() == 0

    def test_delete_requires_id(self, api, pet, food):
        assert api.delete(food_url(pet.id)).status_code == 400

    def test_delete_foreign_is_404(self, api, other_pet, food):
        assert api.delete(f"{food_url(other_pet.id)}?id={food.id}").status_code == 404
        assert Food.objects.count() == 1


# ---------- Медкарта ----------


class TestMedCard:
    def test_missing_card_is_404(self, api, pet):
        """app.js считает 404 нормой («карты ещё нет»), остальное — ошибкой."""
        assert api.get(card_url(pet.id)).status_code == 404

    def test_unknown_pet_is_404(self, api):
        assert api.get(card_url(9999)).status_code == 404

    def test_get(self, api, pet, card):
        assert api.get(card_url(pet.id)).json() == {
            "id": card.id,
            "pet": pet.id,
            "weight": "4.80",
            "allergies": "Курица",
            "chronic_conditions": "",
            "notes": "",
        }

    def test_create(self, api, pet):
        body = {
            "pet": pet.id,
            "weight": "3.5",
            "allergies": "Нет",
            "chronic_conditions": "",
            "notes": "",
        }
        assert api.post(card_url(pet.id), body).status_code == 201
        assert MedCard.objects.get(pet=pet).allergies == "Нет"

    def test_create_with_empty_weight(self, api, pet):
        response = api.post(card_url(pet.id), {"weight": ""})
        assert response.status_code == 201 and response.json()["weight"] is None

    def test_create_twice_is_400(self, api, pet, card):
        assert api.post(card_url(pet.id), {"weight": "3"}).status_code == 400
        assert MedCard.objects.count() == 1

    @pytest.mark.parametrize("weight", ["abc", "99999", "-1", "1.234"])
    def test_create_rejects_bad_weight(self, api, pet, weight):
        assert api.post(card_url(pet.id), {"weight": weight}).status_code == 400
        assert MedCard.objects.count() == 0

    def test_update(self, api, pet, card):
        body = {
            "id": card.id,
            "weight": None,
            "allergies": "Курица",
            "chronic_conditions": "",
            "notes": "н",
        }
        assert api.put(card_url(pet.id), body).status_code == 200
        card.refresh_from_db()
        assert card.weight is None and card.notes == "н"

    def test_update_rejects_bad_weight_and_keeps_data(self, api, pet, card):
        assert (
            api.put(card_url(pet.id), {"id": card.id, "weight": "abc"}).status_code
            == 400
        )
        card.refresh_from_db()
        assert str(card.weight) == "4.80"

    def test_update_foreign_or_unknown_is_404(self, api, other_pet, card):
        assert api.put(card_url(other_pet.id), {"id": card.id}).status_code == 404
        assert api.put(card_url(other_pet.id), {"id": 9999}).status_code == 404

    def test_delete(self, api, pet, card):
        assert api.delete(f"{card_url(pet.id)}?id={card.id}").status_code == 204
        assert MedCard.objects.count() == 0

    def test_delete_requires_id(self, api, pet, card):
        assert api.delete(card_url(pet.id)).status_code == 400

    def test_delete_foreign_is_404(self, api, other_pet, card):
        assert api.delete(f"{card_url(other_pet.id)}?id={card.id}").status_code == 404
        assert MedCard.objects.count() == 1


# ---------- Замеры веса ----------


@pytest.fixture
def weight(pet):
    return WeightEntry.objects.create(pet=pet, weight="4.80", date=date(2026, 10, 1))


class TestWeight:
    def test_list_and_shape(self, api, pet, weight):
        assert api.get(weight_url(pet.id)).json() == [
            {"id": weight.id, "pet": pet.id, "weight": "4.80", "date": "2026-10-01"},
        ]

    def test_list_ordered_by_date(self, api, pet):
        WeightEntry.objects.create(pet=pet, weight="5.10", date=date(2026, 10, 5))
        WeightEntry.objects.create(pet=pet, weight="4.40", date=date(2026, 9, 1))
        data = api.get(weight_url(pet.id)).json()
        assert [row["weight"] for row in data] == ["4.40", "5.10"]

    def test_list_only_own_pet(self, api, pet, other_pet, weight):
        WeightEntry.objects.create(pet=other_pet, weight="9.00", date=date(2026, 10, 2))
        data = api.get(weight_url(pet.id)).json()
        assert [row["id"] for row in data] == [weight.id]

    def test_unknown_pet_is_404(self, api):
        url = weight_url(9999)
        assert api.get(url).status_code == 404
        assert api.post(url, {}).status_code == 404
        assert api.put(url, {"id": 1}).status_code == 404
        assert api.delete(url).status_code == 404

    def test_create(self, api, pet):
        response = api.post(
            weight_url(pet.id), {"weight": "4.95", "date": "2026-10-20"}
        )
        assert response.status_code == 201
        data = response.json()
        assert data["pet"] == pet.id and data["weight"] == "4.95"
        assert WeightEntry.objects.count() == 1

    def test_create_accepts_number_weight(self, api, pet):
        response = api.post(weight_url(pet.id), {"weight": 4.95, "date": "2026-10-20"})
        assert response.json()["weight"] == "4.95"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"weight": ""},
            {"weight": None},
            {"weight": "много"},
            {"weight": "-1"},
            {"weight": "123456"},
            {"date": ""},
            {"date": None},
            {"date": "2026-02-30"},
            {"date": "завтра"},
        ],
    )
    def test_create_rejects_invalid(self, api, pet, overrides):
        body = {"weight": "4.95", "date": "2026-10-20", **overrides}
        assert api.post(weight_url(pet.id), body).status_code == 400
        assert WeightEntry.objects.count() == 0

    def test_create_rejects_invalid_json(self, api, pet):
        assert api.post(weight_url(pet.id), "{").status_code == 400

    def test_update(self, api, pet, weight):
        response = api.put(
            weight_url(pet.id),
            {"id": weight.id, "weight": "5.20", "date": "2026-10-25"},
        )
        assert response.status_code == 200
        weight.refresh_from_db()
        assert str(weight.weight) == "5.20" and weight.date == date(2026, 10, 25)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"weight": ""},
            {"weight": "-2"},
            {"weight": "abc"},
            {"date": "2026-02-30"},
        ],
    )
    def test_update_rejects_invalid_and_keeps_data(self, api, pet, weight, overrides):
        body = {"id": weight.id, "weight": "4.95", "date": "2026-10-20", **overrides}
        assert api.put(weight_url(pet.id), body).status_code == 400
        weight.refresh_from_db()
        assert str(weight.weight) == "4.80"

    def test_update_foreign_or_unknown_is_404(self, api, pet, other_pet, weight):
        body = {"id": weight.id, "weight": "5.20", "date": "2026-10-25"}
        assert api.put(weight_url(other_pet.id), body).status_code == 404
        assert api.put(weight_url(pet.id), {**body, "id": 9999}).status_code == 404

    def test_delete(self, api, pet, weight):
        assert api.delete(f"{weight_url(pet.id)}?id={weight.id}").status_code == 204
        assert not WeightEntry.objects.filter(pk=weight.id).exists()

    def test_delete_requires_id(self, api, pet, weight):
        assert api.delete(weight_url(pet.id)).status_code == 400
        assert WeightEntry.objects.filter(pk=weight.id).exists()

    def test_delete_foreign_or_unknown_is_404(self, api, pet, other_pet, weight):
        assert (
            api.delete(f"{weight_url(other_pet.id)}?id={weight.id}").status_code == 404
        )
        assert api.delete(f"{weight_url(pet.id)}?id=9999").status_code == 404
        assert WeightEntry.objects.count() == 1

    def test_requires_login(self, anon, pet, weight):
        url = weight_url(pet.id)
        assert anon.get(url).status_code == 401
        assert anon.post(url, {}).status_code == 401
        assert anon.put(url, {}).status_code == 401
        assert anon.delete(url).status_code == 401


# ---------- Вес в медкарте попадает на график ----------


class TestMedcardWeightSync:
    def test_create_card_with_weight_makes_entry_for_today(self, api, pet):
        assert (
            api.post(
                card_url(pet.id), {"weight": "4.30", "allergies": "Нет"}
            ).status_code
            == 201
        )
        entry = WeightEntry.objects.get(pet=pet)
        assert str(entry.weight) == "4.30" and entry.date == date.today()

    def test_create_card_without_weight_makes_no_entry(self, api, pet):
        assert api.post(card_url(pet.id), {"weight": ""}).status_code == 201
        assert WeightEntry.objects.count() == 0

    def test_update_card_rewrites_today_entry(self, api, pet, card):
        WeightEntry.objects.create(pet=pet, weight="4.80", date=date.today())
        older = WeightEntry.objects.create(
            pet=pet, weight="4.10", date=date(2026, 9, 1)
        )
        assert (
            api.put(card_url(pet.id), {"id": card.id, "weight": "5.10"}).status_code
            == 200
        )
        entries = WeightEntry.objects.filter(pet=pet)
        assert entries.count() == 2
        assert (
            str(entries.get(pk=older.id).weight) == "4.10"
        )  # старые замеры не трогаем
        assert str(WeightEntry.objects.get(date=date.today()).weight) == "5.10"

    def test_update_card_without_weight_makes_no_entry(self, api, pet, card):
        assert (
            api.put(card_url(pet.id), {"id": card.id, "weight": None}).status_code
            == 200
        )
        assert WeightEntry.objects.count() == 0

    def test_simple_entries_do_not_touch_medcard(self, api, pet, card):
        api.post(weight_url(pet.id), {"weight": "4.95", "date": "2026-10-20"})
        card.refresh_from_db()
        assert str(card.weight) == "4.80" and WeightEntry.objects.count() == 1


# ---------- Тамагочи ----------

TAMAGOCHI = "/user/tamagochi"


class TestTamagochi:
    @pytest.fixture
    def tamagochi(self, owner):
        return Tamagochi.objects.create(owner=owner, name="Бобик", type="dog")

    def test_route(self):
        assert reverse("tamagochi") == TAMAGOCHI

    def test_missing_is_404(self, api):
        """app.js считает 404 нормой («тамагочи ещё нет»)."""
        assert api.get(TAMAGOCHI).status_code == 404

    def test_get(self, api, tamagochi):
        assert api.get(TAMAGOCHI).json() == {
            "id": tamagochi.id,
            "name": "Бобик",
            "type": "dog",
        }

    def test_create_uses_current_user(self, api, owner):
        response = api.post(TAMAGOCHI, {"name": " Мурка ", "type": "cat"})
        assert response.status_code == 201
        pet = Tamagochi.objects.get(owner=owner)
        assert (pet.name, pet.type) == ("Мурка", "cat")

    def test_create_defaults_type(self, api):
        assert api.post(TAMAGOCHI, {"name": "Бобик"}).json()["type"] == "dog"

    @pytest.mark.parametrize("body", [{}, {"name": "   "}])
    def test_create_requires_name(self, api, body):
        assert api.post(TAMAGOCHI, body).status_code == 400

    @pytest.mark.parametrize(
        "body", [{"name": "Б", "type": "fish"}, {"name": "Б" * 21}]
    )
    def test_create_rejects_bad_values(self, api, body):
        assert api.post(TAMAGOCHI, body).status_code == 400
        assert Tamagochi.objects.count() == 0

    def test_create_twice_is_400(self, api, tamagochi):
        assert api.post(TAMAGOCHI, {"name": "Второй"}).status_code == 400
        assert Tamagochi.objects.count() == 1

    def test_update(self, api, tamagochi):
        response = api.put(TAMAGOCHI, {"name": "Шарик", "type": "cat"})
        assert response.status_code == 200
        tamagochi.refresh_from_db()
        assert (tamagochi.name, tamagochi.type) == ("Шарик", "cat")

    def test_update_rejects_bad_values_and_keeps_data(self, api, tamagochi):
        assert api.put(TAMAGOCHI, {"name": ""}).status_code == 400
        assert api.put(TAMAGOCHI, {"name": "Шарик", "type": "fish"}).status_code == 400
        tamagochi.refresh_from_db()
        assert (tamagochi.name, tamagochi.type) == ("Бобик", "dog")

    def test_update_missing_is_404(self, api):
        assert api.put(TAMAGOCHI, {"name": "Шарик"}).status_code == 404

    def test_delete(self, api, tamagochi):
        assert api.delete(TAMAGOCHI).status_code == 204
        assert Tamagochi.objects.count() == 0

    def test_delete_missing_is_404(self, api):
        assert api.delete(TAMAGOCHI).status_code == 404

    def test_requires_login(self, anon, tamagochi):
        assert anon.get(TAMAGOCHI).status_code == 401
        assert anon.delete(TAMAGOCHI).status_code == 401
        assert Tamagochi.objects.count() == 1

    def test_stranger_sees_only_own(self, tamagochi, stranger):
        client = logged_in(stranger)
        assert client.get(TAMAGOCHI).status_code == 404
        assert client.put(TAMAGOCHI, {"name": "Украден"}).status_code == 404
        assert client.delete(TAMAGOCHI).status_code == 404
        tamagochi.refresh_from_db()
        assert tamagochi.name == "Бобик"

    @pytest.mark.parametrize("body", ["[]", "{not json"])
    @pytest.mark.parametrize("method", ["post", "put"])
    def test_bad_json_is_400(self, api, tamagochi, method, body):
        assert api.send(method, TAMAGOCHI, body).status_code == 400


# ---------- Каскады ----------


def test_deleting_pet_removes_related_records(pet, record, food, card):
    WeightEntry.objects.create(pet=pet, weight="4.80", date=date(2026, 10, 1))
    pet.delete()
    assert not (
        History.objects.exists()
        or Food.objects.exists()
        or MedCard.objects.exists()
        or WeightEntry.objects.exists()
    )


# ---------- CSRF и методы ----------


class TestSecurity:
    @pytest.fixture
    def strict(self):
        return ApiClient(Client(enforce_csrf_checks=True))

    @pytest.mark.parametrize("method", ["post", "put", "delete"])
    def test_writes_require_csrf_token(self, strict, pet, record, method):
        url = MAIN if method != "delete" else f"{history_url(pet.id)}?id={record.id}"
        body = {"name": "X", "id": pet.id} if method != "delete" else None
        assert strict.send(method, url, body).status_code == 403
        assert Pet.objects.count() == 1 and History.objects.count() == 1

    def test_write_with_valid_token_passes(self, owner):
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        client.get(MAIN, HTTP_ACCEPT="text/html")  # выдаёт csrftoken
        response = client.post(
            MAIN,
            data=json.dumps({"name": "Рекс"}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        assert response.status_code == 201

    @pytest.mark.parametrize(
        "url_name", ["history_point", "food_point", "med_card_point"]
    )
    def test_unsupported_method_is_405(self, api, pet, url_name):
        assert (
            api.send("patch", reverse(url_name, args=[pet.id]), {}).status_code == 405
        )

    def test_main_does_not_support_delete(self, api):
        assert api.delete(MAIN).status_code == 405


# ---------- Доступ: без входа и к чужим данным ----------


class TestAccess:
    def test_page_is_open_without_login(self, anon):
        response = anon.client.get(MAIN, HTTP_ACCEPT="text/html")
        assert response.status_code == 200 and b"<html" in response.content

    @pytest.mark.parametrize("method", ["get", "post", "put"])
    def test_pets_api_requires_login(self, anon, pet, method):
        response = (
            anon.get(MAIN)
            if method == "get"
            else anon.send(method, MAIN, {"id": pet.id, "name": "X"})
        )
        assert response.status_code == 401
        pet.refresh_from_db()
        assert pet.name == "Барсик" and Pet.objects.count() == 1

    @pytest.mark.parametrize(
        "url_name", ["history_point", "food_point", "med_card_point", "weight_point"]
    )
    def test_pet_resources_require_login(self, anon, pet, url_name):
        assert anon.get(reverse(url_name, args=[pet.id])).status_code == 401

    def test_pet_list_shows_only_own_pets(self, pet, stranger):
        Pet.objects.create(owner=stranger, name="Чужой")
        assert [p["name"] for p in logged_in(stranger).get(MAIN).json()] == ["Чужой"]

    def test_cannot_update_foreign_pet(self, pet, stranger):
        response = logged_in(stranger).put(MAIN, {"id": pet.id, "name": "Украден"})
        assert response.status_code == 404
        pet.refresh_from_db()
        assert pet.name == "Барсик"

    @pytest.mark.parametrize(
        "url_name", ["history_point", "food_point", "med_card_point", "weight_point"]
    )
    def test_foreign_pet_resources_are_404(
        self, pet, record, food, card, stranger, url_name
    ):
        client = logged_in(stranger)
        url = reverse(url_name, args=[pet.id])
        assert client.get(url).status_code == 404
        assert (
            client.post(
                url, {"title": "x", "name": "x", "date": "2026-10-17"}
            ).status_code
            == 404
        )
        assert client.delete(f"{url}?id=1").status_code == 404
        assert (
            History.objects.count()
            == Food.objects.count()
            == MedCard.objects.count()
            == 1
        )
        assert WeightEntry.objects.count() == 0


# ---------- Регистрация, вход и выход ----------

REGISTER = "/user/auth/register"
LOGIN = "/user/auth/login"
LOGOUT = "/user/auth/logout"
ME = "/user/auth/me"
PASSWORD_URL = "/user/auth/password"
PASSWORD = "Kot-Barsik-2026"


def register_body(**overrides):
    body = {
        "username": "anna",
        "email": "Anna@Example.com",
        "phone": "",
        "password": PASSWORD,
    }
    return {**body, **overrides}


@pytest.fixture
def member():
    return get_user_model().objects.create_user(
        username="anna", email="anna@example.com", password=PASSWORD
    )


class TestAuth:
    def test_auth_routes(self):
        names = ("register", "login", "logout", "me", "password")
        assert [reverse(n) for n in names] == [
            REGISTER,
            LOGIN,
            LOGOUT,
            ME,
            PASSWORD_URL,
        ]

    def test_register_creates_user_and_logs_in(self, anon):
        response = anon.post(REGISTER, register_body(phone="+7 900 000-00-00"))
        assert response.status_code == 201
        data = response.json()
        assert data["username"] == "anna" and data["email"] == "anna@example.com"
        assert "password" not in data
        user = get_user_model().objects.get(username="anna")
        assert user.check_password(PASSWORD) and user.phone == "+7 900 000-00-00"
        assert anon.get(ME).json()["id"] == user.id

    def test_registered_user_owns_new_pets(self, anon):
        anon.post(REGISTER, register_body())
        pet_id = anon.post(MAIN, {"name": "Рекс"}).json()["id"]
        assert Pet.objects.get(pk=pet_id).owner.username == "anna"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"username": ""},
            {"email": ""},
            {"password": ""},
            {"email": "не-почта"},
            {"username": "с пробелом"},
            {"password": "12345678"},  # слишком простой
            {"password": "short"},
            {"password": "anna@example.com"},  # похож на почту
        ],
    )
    def test_register_rejects_invalid(self, anon, overrides):
        response = anon.post(REGISTER, register_body(**overrides))
        assert response.status_code == 400 and response.json()["detail"]
        assert not get_user_model().objects.exists()

    def test_register_rejects_taken_username_and_email(self, anon, member):
        assert (
            anon.post(REGISTER, register_body(email="new@example.com")).status_code
            == 400
        )
        response = anon.post(REGISTER, register_body(username="other"))
        assert response.status_code == 400
        assert "почт" in response.json()["detail"]
        assert get_user_model().objects.count() == 1

    def test_register_rejects_invalid_json(self, anon):
        assert anon.post(REGISTER, "{not json").status_code == 400

    def test_register_default_timezone_is_utc(self, anon):
        response = anon.post(REGISTER, register_body())
        assert response.status_code == 201
        assert response.json()["timezone"] == "UTC"
        assert get_user_model().objects.get(username="anna").timezone == "UTC"

    def test_register_blank_timezone_defaults_to_utc(self, anon):
        for value in ("", "  "):
            response = anon.post(REGISTER, register_body(timezone=value))
            assert response.status_code == 201
            assert response.json()["timezone"] == "UTC"
            get_user_model().objects.all().delete()

    def test_register_saves_timezone(self, anon):
        response = anon.post(REGISTER, register_body(timezone="Europe/Moscow"))
        assert response.status_code == 201
        assert response.json()["timezone"] == "Europe/Moscow"
        assert get_user_model().objects.get(username="anna").timezone == "Europe/Moscow"

    @pytest.mark.parametrize(
        "timezone", ["Mars/Olympus", 123, ["Europe/Moscow"], "Europe/Moscow; DROP"]
    )
    def test_register_rejects_invalid_timezone(self, anon, timezone):
        response = anon.post(REGISTER, register_body(timezone=timezone))
        assert response.status_code == 400
        assert response.json()["detail"] == "Неизвестный часовой пояс."
        assert not get_user_model().objects.exists()

    @pytest.mark.parametrize("login", ["anna", "anna@example.com", "ANNA@example.com"])
    def test_login_by_username_or_email(self, anon, member, login):
        response = anon.post(LOGIN, {"login": login, "password": PASSWORD})
        assert response.status_code == 200 and response.json()["username"] == "anna"
        assert anon.get(ME).status_code == 200

    @pytest.mark.parametrize(
        "body",
        [
            {"login": "anna", "password": "wrong"},
            {"login": "nobody", "password": PASSWORD},
            {"login": "", "password": ""},
            {},
        ],
    )
    def test_login_rejects_bad_credentials(self, anon, member, body):
        assert anon.post(LOGIN, body).status_code == 400
        assert anon.get(ME).status_code == 401

    def test_inactive_user_cannot_login(self, anon, member):
        member.is_active = False
        member.save()
        assert (
            anon.post(LOGIN, {"login": "anna", "password": PASSWORD}).status_code == 400
        )

    def test_logout(self, anon, member, pet):
        anon.post(LOGIN, {"login": "anna", "password": PASSWORD})
        assert anon.post(LOGOUT).status_code == 204
        assert anon.get(ME).status_code == 401
        assert anon.get(MAIN).status_code == 401

    def test_logout_without_login_is_ok(self, anon):
        assert anon.post(LOGOUT).status_code == 204

    def test_logout_requires_post(self, api):
        assert api.get(LOGOUT).status_code == 405
        assert api.get(ME).status_code == 200

    def test_me_requires_login(self, anon):
        assert anon.get(ME).status_code == 401

    def test_auth_writes_require_csrf(self, member):
        client = ApiClient(Client(enforce_csrf_checks=True))
        assert (
            client.post(LOGIN, {"login": "anna", "password": PASSWORD}).status_code
            == 403
        )
        assert (
            client.post(
                REGISTER, register_body(username="new", email="n@example.com")
            ).status_code
            == 403
        )


# ---------- Профиль: редактирование и смена пароля ----------


def profile_body(**overrides):
    body = {
        "username": "anna",
        "email": "anna@example.com",
        "phone": "",
        "first_name": "",
        "last_name": "",
    }
    return {**body, **overrides}


class TestProfile:
    def test_me_json_shape(self, api, owner):
        data = api.get(ME).json()
        assert set(data) == {
            "id",
            "username",
            "email",
            "phone",
            "first_name",
            "last_name",
            "date_joined",
            "is_staff",
            "language",
            "timezone",
        }
        assert data["date_joined"] == owner.date_joined.date().isoformat()
        assert data["timezone"] == "UTC"

    def test_update_profile(self, api, owner):
        body = profile_body(
            email=" Anna@Example.com ",
            phone="+7 900",
            first_name="Анна",
            last_name="Котова",
        )
        response = api.put(ME, body)
        assert response.status_code == 200
        data = response.json()
        assert data["username"] == "anna" and data["email"] == "anna@example.com"
        assert data["first_name"] == "Анна" and data["last_name"] == "Котова"
        owner.refresh_from_db()
        assert owner.username == "anna" and owner.phone == "+7 900"

    def test_update_keeps_session(self, api):
        api.put(ME, profile_body(username="renamed"))
        assert api.get(ME).json()["username"] == "renamed"

    def test_update_timezone(self, api, owner):
        response = api.put(ME, profile_body(timezone="Europe/Moscow"))
        assert response.status_code == 200
        assert response.json()["timezone"] == "Europe/Moscow"
        owner.refresh_from_db()
        assert owner.timezone == "Europe/Moscow"

    def test_update_keeps_timezone_when_not_sent(self, api, owner):
        owner.timezone = "Asia/Vladivostok"
        owner.save()
        response = api.put(ME, profile_body(first_name="Анна"))
        assert response.status_code == 200
        assert response.json()["timezone"] == "Asia/Vladivostok"
        owner.refresh_from_db()
        assert owner.timezone == "Asia/Vladivostok"

    @pytest.mark.parametrize("timezone", ["Mars/Olympus", "", "  ", 123, None])
    def test_update_rejects_invalid_timezone(self, api, owner, timezone):
        owner.timezone = "Europe/Moscow"
        owner.save()
        response = api.put(ME, profile_body(timezone=timezone))
        assert response.status_code == 400
        assert response.json()["detail"] == "Неизвестный часовой пояс."
        owner.refresh_from_db()
        assert owner.timezone == "Europe/Moscow"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"username": ""},
            {"email": ""},
            {"username": "с пробелом"},
            {"email": "не-почта"},
            {"phone": "1" * 21},
        ],
    )
    def test_update_rejects_invalid(self, api, owner, overrides):
        response = api.put(ME, profile_body(**overrides))
        assert response.status_code == 400 and response.json()["detail"]
        owner.refresh_from_db()
        assert owner.username == "owner" and owner.email == "owner@example.com"

    def test_update_rejects_taken_username_and_email(self, api, owner, stranger):
        assert api.put(ME, profile_body(username="stranger")).status_code == 400
        response = api.put(ME, profile_body(email="stranger@example.com"))
        assert response.status_code == 400 and "почт" in response.json()["detail"]
        owner.refresh_from_db()
        assert owner.username == "owner"

    def test_update_own_email_unchanged_is_ok(self, api):
        assert (
            api.put(
                ME, profile_body(username="owner", email="owner@example.com")
            ).status_code
            == 200
        )

    def test_update_rejects_invalid_json(self, api):
        assert api.put(ME, "{not json").status_code == 400

    def test_profile_requires_login(self, anon):
        assert anon.put(ME, profile_body()).status_code == 401
        assert anon.post(PASSWORD_URL, {}).status_code == 401

    def test_change_password(self, member):
        client = logged_in(member)
        response = client.post(
            PASSWORD_URL, {"old_password": PASSWORD, "new_password": "Pes-Reks-2027"}
        )
        assert response.status_code == 204
        member.refresh_from_db()
        assert member.check_password("Pes-Reks-2027")
        assert client.get(ME).status_code == 200  # сессия не сбросилась

    @pytest.mark.parametrize(
        "body",
        [
            {"old_password": "wrong", "new_password": "Pes-Reks-2027"},
            {"old_password": PASSWORD, "new_password": ""},
            {"old_password": PASSWORD, "new_password": "12345678"},
            {"old_password": PASSWORD, "new_password": "anna@example.com"},
            {},
        ],
    )
    def test_change_password_rejects_invalid(self, member, body):
        response = logged_in(member).post(PASSWORD_URL, body)
        assert response.status_code == 400 and response.json()["detail"]
        member.refresh_from_db()
        assert member.check_password(PASSWORD)

    def test_profile_writes_require_csrf(self, member):
        client = Client(enforce_csrf_checks=True)
        client.force_login(member)
        client = ApiClient(client)
        assert client.put(ME, profile_body(username="x")).status_code == 403
        assert (
            client.post(
                PASSWORD_URL,
                {"old_password": PASSWORD, "new_password": "Pes-Reks-2027"},
            ).status_code
            == 403
        )


TIMEZONE_URL = "/user/auth/timezone"


class TestTimezone:
    def test_model_defaults_and_validation(self, owner):
        assert owner.timezone == "UTC"
        validate_timezone("Europe/Moscow")
        validate_timezone("UTC")
        for bad in ("Mars/Olympus", "", "Europe/Moscow ", 123):
            with pytest.raises(ValidationError):
                validate_timezone(bad)
        owner.timezone = "Europe/Moscow"
        owner.full_clean(exclude=["password"])
        owner.timezone = "Nowhere/City"
        with pytest.raises(ValidationError):
            owner.full_clean(exclude=["password"])

    def test_requires_login(self, anon):
        response = anon.post(TIMEZONE_URL, {"timezone": "Europe/Moscow"})
        assert response.status_code == 401

    def test_requires_csrf(self, owner):
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        response = ApiClient(client).post(TIMEZONE_URL, {"timezone": "Europe/Moscow"})
        assert response.status_code == 403
        owner.refresh_from_db()
        assert owner.timezone == "UTC"

    def test_only_post(self, api):
        assert api.get(TIMEZONE_URL).status_code == 405

    def test_updates_timezone(self, api, owner):
        response = api.post(TIMEZONE_URL, {"timezone": "Europe/Moscow"})
        assert response.status_code == 200
        assert response.json() == {"timezone": "Europe/Moscow"}
        owner.refresh_from_db()
        assert owner.timezone == "Europe/Moscow"

    @pytest.mark.parametrize(
        "body",
        [
            {"timezone": "Mars/Olympus"},
            {"timezone": "  "},
            {"timezone": ""},
            {"timezone": None},
            {"timezone": 123},
            {},
        ],
    )
    def test_rejects_invalid_timezone(self, api, owner, body):
        owner.timezone = "Europe/Moscow"
        owner.save()
        response = api.post(TIMEZONE_URL, body)
        assert response.status_code == 400
        assert response.json()["detail"] == "Неизвестный часовой пояс."
        owner.refresh_from_db()
        assert owner.timezone == "Europe/Moscow"

    def test_error_in_english(self, member):
        client = Client(HTTP_ACCEPT_LANGUAGE="en")
        client.force_login(member)
        response = ApiClient(client).post(TIMEZONE_URL, {"timezone": "Bad/Zone"})
        assert response.status_code == 400
        assert response.json()["detail"] == "Unknown timezone."


# ---------- Контракт с app.js: полный круг запросов ----------


def test_full_cycle_like_the_frontend(api):
    """Создать питомца → напоминание → отметить выполненным → удалить."""
    pet_id = api.post(
        MAIN, {"name": "Рекс", "species": "Собака", "breed": "", "birth_date": None}
    ).json()["id"]
    created = api.post(
        history_url(pet_id), history_body(Pet.objects.get(pk=pet_id))
    ).json()
    assert created["done"] is False

    created.update(done=True, time="09:30")  # app.js отправляет время как HH:MM
    done = api.put(history_url(pet_id), created).json()
    assert done["done"] is True and done["time"] == "09:30:00"

    assert [r["done"] for r in api.get(history_url(pet_id)).json()] == [True]

    assert api.delete(f"{history_url(pet_id)}?id={created['id']}").status_code == 204
    assert api.get(history_url(pet_id)).json() == []


# ---------- Ветки, не покрытые выше ----------


def test_site_root_redirects_to_main(client):
    response = client.get("/")
    assert response.status_code == 302 and response.url == MAIN


class TestMainExtra:
    def test_update_pet_rejects_invalid_json(self, api, pet):
        assert api.put(MAIN, "{not json").status_code == 400

    def test_update_pet_without_id_is_404(self, api, pet):
        assert api.put(MAIN, {"name": "X"}).status_code == 404

    def test_update_pet_defaults_species_and_strips_name(self, api, pet):
        data = api.put(MAIN, {"id": pet.id, "name": "  Мурзик "}).json()
        assert (
            data["name"] == "Мурзик"
            and data["species"] == "Кот"
            and data["breed"] == ""
        )

    def test_update_pet_rejects_too_long_name(self, api, pet):
        assert api.put(MAIN, {"id": pet.id, "name": "я" * 101}).status_code == 400
        pet.refresh_from_db()
        assert pet.name == "Барсик"

    def test_create_pet_with_birth_date(self, api):
        assert (
            api.post(MAIN, {"name": "Рекс", "birth_date": "2020-01-31"}).json()[
                "birth_date"
            ]
            == "2020-01-31"
        )


class TestHistoryExtra:
    def test_update_rejects_invalid_json(self, api, pet, record):
        assert api.put(history_url(pet.id), "{").status_code == 400

    def test_update_without_id_is_404(self, api, pet, record):
        assert (
            api.put(
                history_url(pet.id), {"title": "Т", "date": "2026-10-17"}
            ).status_code
            == 404
        )

    def test_update_keeps_type_and_done_when_not_sent(self, api, pet):
        record = History.objects.create(
            pet=pet, type="Препарат", title="Т", date=date(2026, 1, 1), done=True
        )
        api.put(
            history_url(pet.id), {"id": record.id, "title": "Т2", "date": "2026-01-01"}
        )
        record.refresh_from_db()
        assert (record.type, record.done, record.title) == ("Препарат", True, "Т2")

    def test_update_clears_next_date(self, api, pet, record):
        api.put(
            history_url(pet.id),
            {"id": record.id, "title": "Т", "date": "2026-10-17", "next_date": ""},
        )
        record.refresh_from_db()
        assert record.next_date is None

    def test_update_rejects_bad_next_date(self, api, pet, record):
        body = {
            "id": record.id,
            "title": "Т",
            "date": "2026-10-17",
            "next_date": "2026-02-30",
        }
        assert api.put(history_url(pet.id), body).status_code == 400

    def test_create_with_note_and_next_date(self, api, pet):
        data = api.post(
            history_url(pet.id), history_body(pet, note="н", next_date="2027-01-01")
        ).json()
        assert data["note"] == "н" and data["next_date"] == "2027-01-01"

    def test_create_rejects_too_long_title(self, api, pet):
        assert (
            api.post(
                history_url(pet.id), history_body(pet, title="я" * 201)
            ).status_code
            == 400
        )


class TestFoodExtra:
    def test_unknown_pet_put_and_delete_are_404(self, api):
        assert api.put(food_url(9999), {}).status_code == 404
        assert api.delete(f"{food_url(9999)}?id=1").status_code == 404

    def test_create_with_all_fields(self, api, pet):
        body = food_body(pet, preference="Понравилось", reaction="Зуд")
        data = api.post(food_url(pet.id), body).json()
        assert data["preference"] == "Понравилось" and data["reaction"] == "Зуд"

    def test_create_uses_pet_from_url_not_body(self, api, pet, other_pet):
        assert api.post(food_url(pet.id), food_body(other_pet)).json()["pet"] == pet.id

    def test_create_rejects_invalid_json(self, api, pet):
        assert api.post(food_url(pet.id), "{").status_code == 400

    def test_create_rejects_too_long_name(self, api, pet):
        assert (
            api.post(food_url(pet.id), food_body(pet, name="я" * 201)).status_code
            == 400
        )

    def test_update_rejects_invalid_json(self, api, pet, food):
        assert api.put(food_url(pet.id), "{").status_code == 400

    @pytest.mark.parametrize(
        "overrides", [{"name": ""}, {"date": ""}, {"date": "2026-02-30"}]
    )
    def test_update_rejects_invalid_and_does_not_change(
        self, api, pet, food, overrides
    ):
        assert (
            api.put(
                food_url(pet.id), food_body(pet, id=food.id, **overrides)
            ).status_code
            == 400
        )
        food.refresh_from_db()
        assert food.name == "Royal Canin"

    def test_update_keeps_status_preference_reaction_when_empty(self, api, pet):
        item = Food.objects.create(
            pet=pet,
            name="К",
            date=date(2026, 1, 1),
            status="Подошло",
            preference="Понравилось",
            reaction="Нет",
        )
        body = {
            "id": item.id,
            "name": "К",
            "date": "2026-01-01",
            "status": "",
            "preference": "",
            "reaction": "",
        }
        assert api.put(food_url(pet.id), body).status_code == 200
        item.refresh_from_db()
        assert (item.status, item.preference, item.reaction) == (
            "Подошло",
            "Понравилось",
            "Нет",
        )

    def test_delete_unknown_or_garbage_id(self, api, pet, food):
        assert api.delete(f"{food_url(pet.id)}?id=9999").status_code == 404
        assert api.delete(f"{food_url(pet.id)}?id=abc").status_code == 400
        assert Food.objects.count() == 1


class TestMedCardExtra:
    def test_unknown_pet_write_is_404(self, api):
        assert api.post(card_url(9999), {}).status_code == 404
        assert api.put(card_url(9999), {}).status_code == 404
        assert api.delete(f"{card_url(9999)}?id=1").status_code == 404

    def test_create_with_numeric_weight(self, api, pet):
        assert api.post(card_url(pet.id), {"weight": 4.5}).json()["weight"] == "4.5"

    def test_create_with_empty_object(self, api, pet):
        data = api.post(card_url(pet.id), {}).json()
        assert (
            data["weight"] is None and data["allergies"] == "" and data["pet"] == pet.id
        )

    def test_create_rejects_invalid_json(self, api, pet):
        assert api.post(card_url(pet.id), "{").status_code == 400

    def test_update_rejects_invalid_json(self, api, pet, card):
        assert api.put(card_url(pet.id), "{").status_code == 400

    def test_update_rejects_negative_weight(self, api, pet, card):
        assert (
            api.put(card_url(pet.id), {"id": card.id, "weight": "-0.5"}).status_code
            == 400
        )
        card.refresh_from_db()
        assert str(card.weight) == "4.80"

    def test_update_clears_text_fields(self, api, pet, card):
        api.put(card_url(pet.id), {"id": card.id, "weight": "5"})
        card.refresh_from_db()
        assert card.allergies == "" and str(card.weight) == "5.00"

    def test_delete_unknown_or_garbage_id(self, api, pet, card):
        assert api.delete(f"{card_url(pet.id)}?id=9999").status_code == 404
        assert api.delete(f"{card_url(pet.id)}?id=abc").status_code == 400
        assert MedCard.objects.count() == 1

    def test_can_create_again_after_delete(self, api, pet, card):
        api.delete(f"{card_url(pet.id)}?id={card.id}")
        assert api.post(card_url(pet.id), {"weight": "3"}).status_code == 201


class TestAuthExtra:
    def test_login_rejects_invalid_json(self, anon):
        assert anon.post(LOGIN, "{not json").status_code == 400

    def test_login_by_unknown_email(self, anon, member):
        assert (
            anon.post(
                LOGIN, {"login": "nobody@example.com", "password": PASSWORD}
            ).status_code
            == 400
        )

    def test_login_strips_login(self, anon, member):
        assert (
            anon.post(LOGIN, {"login": "  anna ", "password": PASSWORD}).status_code
            == 200
        )

    def test_register_strips_fields(self, anon):
        response = anon.post(
            REGISTER,
            register_body(username=" anna ", email=" Anna@Example.com ", phone=" 123 "),
        )
        assert response.status_code == 201
        user = get_user_model().objects.get()
        assert (user.username, user.email, user.phone) == (
            "anna",
            "anna@example.com",
            "123",
        )

    def test_register_rejects_password_like_username(self, anon):
        assert (
            anon.post(
                REGISTER, register_body(username="barsik2026", password="barsik2026")
            ).status_code
            == 400
        )

    @pytest.mark.parametrize("url", [REGISTER, LOGIN])
    def test_auth_endpoints_require_post(self, anon, url):
        assert anon.get(url).status_code == 405

    def test_password_change_requires_post(self, api):
        assert api.get(PASSWORD_URL).status_code == 405

    def test_password_change_rejects_invalid_json(self, api):
        assert api.post(PASSWORD_URL, "{not json").status_code == 400

    def test_me_does_not_support_post(self, api):
        assert api.post(ME, {}).status_code == 405

    def test_failed_profile_update_does_not_touch_session_user(self, api):
        api.put(ME, profile_body(email="не-почта"))
        assert api.get(ME).json()["email"] == "owner@example.com"


@pytest.mark.parametrize("body", ["[]", "1", '"строка"', "null"])
@pytest.mark.parametrize(
    "method, url_name",
    [
        ("post", "main"),
        ("put", "main"),
        ("post", "history_point"),
        ("put", "history_point"),
        ("post", "food_point"),
        ("put", "food_point"),
        ("post", "med_card_point"),
        ("put", "med_card_point"),
        ("post", "register"),
        ("post", "login"),
        ("put", "me"),
        ("post", "password"),
    ],
)
def test_non_object_json_is_400(api, pet, method, url_name, body):
    """JSON, который не является объектом, — это 400, а не 500."""
    args = [pet.id] if url_name.endswith("_point") else []
    assert api.send(method, reverse(url_name, args=args), body).status_code == 400


# ---------- Тамагочи: дополнительные проверки ----------


class TestTamagochiExtra:
    @pytest.fixture
    def tamagochi(self, owner):
        return Tamagochi.objects.create(owner=owner, name="Бобик", type="dog")

    def test_create_returns_saved_record(self, api, owner):
        data = api.post(TAMAGOCHI, {"name": "Мурка", "type": "cat"}).json()
        assert data == {
            "id": Tamagochi.objects.get(owner=owner).id,
            "name": "Мурка",
            "type": "cat",
        }

    def test_update_returns_saved_record(self, api, tamagochi):
        data = api.put(TAMAGOCHI, {"name": "Шарик", "type": "cat"}).json()
        assert data == {"id": tamagochi.id, "name": "Шарик", "type": "cat"}

    def test_update_keeps_type_when_not_sent(self, api, owner):
        Tamagochi.objects.create(owner=owner, name="Мурка", type="cat")
        assert api.put(TAMAGOCHI, {"name": "Мурёна"}).json()["type"] == "cat"

    def test_update_trims_name(self, api, tamagochi):
        assert api.put(TAMAGOCHI, {"name": "  Шарик  "}).json()["name"] == "Шарик"

    def test_name_of_max_length_is_ok(self, api):
        assert api.post(TAMAGOCHI, {"name": "я" * 20}).status_code == 201

    def test_update_rejects_too_long_name(self, api, tamagochi):
        assert api.put(TAMAGOCHI, {"name": "я" * 21}).status_code == 400
        tamagochi.refresh_from_db()
        assert tamagochi.name == "Бобик"

    def test_update_ignores_id_in_body(self, api, tamagochi, stranger):
        """Обновляется всегда тамагочи текущего пользователя, id из тела не важен."""
        foreign = Tamagochi.objects.create(owner=stranger, name="Чужой")
        api.put(TAMAGOCHI, {"id": foreign.id, "name": "Шарик"})
        foreign.refresh_from_db()
        tamagochi.refresh_from_db()
        assert (foreign.name, tamagochi.name) == ("Чужой", "Шарик")

    def test_can_create_again_after_delete(self, api, tamagochi):
        api.delete(TAMAGOCHI)
        assert api.post(TAMAGOCHI, {"name": "Новый"}).status_code == 201

    def test_users_have_separate_tamagochi(self, api, tamagochi, stranger):
        client = logged_in(stranger)
        assert (
            client.post(TAMAGOCHI, {"name": "Мурка", "type": "cat"}).status_code == 201
        )
        assert api.get(TAMAGOCHI).json()["name"] == "Бобик"
        assert client.get(TAMAGOCHI).json()["name"] == "Мурка"

    @pytest.mark.parametrize("body", ["null", "1", '"строка"'])
    @pytest.mark.parametrize("method", ["post", "put"])
    def test_non_object_json_is_400(self, api, tamagochi, method, body):
        assert api.send(method, TAMAGOCHI, body).status_code == 400

    @pytest.mark.parametrize("method", ["post", "put"])
    def test_writes_require_login(self, anon, method):
        assert anon.send(method, TAMAGOCHI, {"name": "Бобик"}).status_code == 401
        assert Tamagochi.objects.count() == 0

    def test_logout_closes_access(self, owner, tamagochi):
        client = logged_in(owner)
        client.post(LOGOUT)
        assert client.get(TAMAGOCHI).status_code == 401

    @pytest.mark.parametrize("method", ["post", "put", "delete"])
    def test_writes_require_csrf_token(self, owner, tamagochi, method):
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        body = None if method == "delete" else {"name": "Шарик"}
        assert ApiClient(client).send(method, TAMAGOCHI, body).status_code == 403
        tamagochi.refresh_from_db()
        assert tamagochi.name == "Бобик"

    def test_unsupported_method_is_405(self, api):
        assert api.send("patch", TAMAGOCHI, {}).status_code == 405


class TestTamagochiModel:
    def test_str(self, owner):
        assert str(Tamagochi(owner=owner, name="Бобик")) == "Бобик"

    def test_default_type_is_dog(self, owner):
        assert Tamagochi.objects.create(owner=owner, name="Бобик").type == "dog"

    def test_one_per_user_in_database(self, owner):
        Tamagochi.objects.create(owner=owner, name="Первый")
        with pytest.raises(IntegrityError), transaction.atomic():
            Tamagochi.objects.create(owner=owner, name="Второй")

    def test_deleting_user_removes_tamagochi(self, owner):
        Tamagochi.objects.create(owner=owner, name="Бобик")
        owner.delete()
        assert not Tamagochi.objects.exists()

    def test_deleting_pets_keeps_tamagochi(self, owner, pet):
        Tamagochi.objects.create(owner=owner, name="Бобик")
        pet.delete()
        assert Tamagochi.objects.count() == 1

    def test_accessible_from_user(self, owner):
        pet = Tamagochi.objects.create(owner=owner, name="Бобик")
        owner.refresh_from_db()
        assert owner.tamagochi == pet


class TestTamagochiPage:
    def test_page_loads_widget_before_app(self, client):
        page = client.get(MAIN, HTTP_ACCEPT="text/html").content.decode()
        widget, helpers, app = (
            page.index(f"js/{name}.js") for name in ("pet-widget", "pet-app", "app")
        )
        assert widget < helpers < app

    def test_admin_lists_tamagochi(self, owner):
        admin_user = get_user_model().objects.create(
            username="admin",
            email="admin@example.com",
            is_staff=True,
            is_superuser=True,
        )
        Tamagochi.objects.create(owner=owner, name="Бобик")
        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("admin:main_api_tamagochi_changelist"))
        assert response.status_code == 200 and "Бобик" in response.content.decode()


# ---------- Фото питомца ----------


def photo_url(pet_id):
    return reverse("pet_photo_point", args=[pet_id])


def image_file(name="cat.png", size=(10, 10), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, "green").save(buffer, fmt)
    return SimpleUploadedFile(
        name, buffer.getvalue(), content_type=f"image/{fmt.lower()}"
    )


class TestPetPhoto:
    @pytest.fixture(autouse=True)
    def media(self, settings, tmp_path):
        """Файлы из тестов пишутся во временную папку, а не в настоящую media."""
        settings.MEDIA_ROOT = tmp_path
        return tmp_path

    def upload(self, api, pet_id, file):
        return api.client.post(
            photo_url(pet_id), {"photo": file}, HTTP_ACCEPT="application/json"
        )

    def test_route(self, pet):
        assert photo_url(pet.id) == f"/user/pet_photo/{pet.id}"

    def test_upload(self, api, pet, media):
        response = self.upload(api, pet.id, image_file())
        assert response.status_code == 200
        pet.refresh_from_db()
        assert pet.photo.name.startswith("pets/")
        assert (media / pet.photo.name).exists()
        assert response.json()["photo"] == pet.photo.url

    def test_photo_url_is_in_pet_list(self, api, pet):
        self.upload(api, pet.id, image_file())
        photo = api.get(MAIN).json()[0]["photo"]
        assert photo.startswith("/media/pets/")

    @pytest.mark.parametrize(
        "fmt, name", [("JPEG", "cat.jpg"), ("GIF", "cat.gif"), ("WEBP", "cat.webp")]
    )
    def test_upload_other_formats(self, api, pet, fmt, name):
        assert self.upload(api, pet.id, image_file(name, fmt=fmt)).status_code == 200

    def test_replace_removes_old_file(self, api, pet, media):
        self.upload(api, pet.id, image_file("first.png"))
        pet.refresh_from_db()
        old = media / pet.photo.name
        self.upload(api, pet.id, image_file("second.png"))
        pet.refresh_from_db()
        assert not old.exists() and (media / pet.photo.name).exists()

    def test_upload_keeps_other_fields(self, api, pet):
        self.upload(api, pet.id, image_file())
        pet.refresh_from_db()
        assert (pet.name, pet.species, pet.breed) == ("Барсик", "Кот", "Британский")

    def test_upload_requires_file(self, api, pet):
        response = api.client.post(
            photo_url(pet.id), {}, HTTP_ACCEPT="application/json"
        )
        assert (
            response.status_code == 400
            and response.json()["detail"] == "Выберите фото."
        )

    def test_upload_rejects_not_image(self, api, pet):
        file = SimpleUploadedFile("cat.png", b"not an image", content_type="image/png")
        response = self.upload(api, pet.id, file)
        assert (
            response.status_code == 400 and "изображение" in response.json()["detail"]
        )
        pet.refresh_from_db()
        assert not pet.photo

    def test_upload_rejects_too_big(self, api, pet, monkeypatch):
        monkeypatch.setattr("main_api.views.PHOTO_MAX_SIZE", 10)
        response = self.upload(api, pet.id, image_file())
        assert response.status_code == 400 and "5 МБ" in response.json()["detail"]
        pet.refresh_from_db()
        assert not pet.photo

    def test_failed_upload_keeps_old_photo(self, api, pet, media):
        self.upload(api, pet.id, image_file())
        pet.refresh_from_db()
        old = pet.photo.name
        self.upload(
            api, pet.id, SimpleUploadedFile("x.png", b"oops", content_type="image/png")
        )
        pet.refresh_from_db()
        assert pet.photo.name == old and (media / old).exists()

    def test_delete(self, api, pet, media):
        self.upload(api, pet.id, image_file())
        pet.refresh_from_db()
        path = media / pet.photo.name
        response = api.delete(photo_url(pet.id))
        assert response.status_code == 200 and response.json()["photo"] is None
        pet.refresh_from_db()
        assert not pet.photo and not path.exists()

    def test_delete_without_photo_is_ok(self, api, pet):
        assert api.delete(photo_url(pet.id)).json()["photo"] is None

    def test_unknown_pet_is_404(self, api):
        assert self.upload(api, 9999, image_file()).status_code == 404
        assert api.delete(photo_url(9999)).status_code == 404

    def test_foreign_pet_is_404(self, pet, stranger):
        client = logged_in(stranger)
        assert self.upload(client, pet.id, image_file()).status_code == 404
        assert client.delete(photo_url(pet.id)).status_code == 404
        pet.refresh_from_db()
        assert not pet.photo

    def test_requires_login(self, anon, pet):
        assert self.upload(anon, pet.id, image_file()).status_code == 401
        assert anon.delete(photo_url(pet.id)).status_code == 401

    def test_requires_csrf_token(self, owner, pet):
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        assert self.upload(ApiClient(client), pet.id, image_file()).status_code == 403

    @pytest.mark.parametrize("method", ["get", "put"])
    def test_unsupported_method_is_405(self, api, pet, method):
        assert (
            api.send(
                method, photo_url(pet.id), {} if method == "put" else None
            ).status_code
            == 405
        )

    def test_updating_pet_card_keeps_photo(self, api, pet):
        self.upload(api, pet.id, image_file())
        response = api.put(MAIN, {"id": pet.id, "name": "Барсик", "photo": None})
        assert response.json()["photo"].startswith("/media/pets/")


JUDGE = "/user/auth/judge"
# Тестовый пароль жюри: в приложении он берётся только из окружения.
JUDGE_PASSWORD = "test-judge-password-2026"


@pytest.fixture
def judge_password(settings):
    settings.JUDGE_LOGIN_PASSWORD = JUDGE_PASSWORD
    return JUDGE_PASSWORD


def judge(client, name="Иван Петров", password=JUDGE_PASSWORD):
    return client.post(JUDGE, {"name": name, "password": password})


@pytest.mark.usefixtures("judge_password")
class TestJudgeLogin:
    def test_route(self):
        assert reverse("judge_login") == JUDGE

    def test_judge_logs_in_by_name_and_password(self, anon):
        response = judge(anon)
        assert response.status_code == 200
        data = response.json()
        assert (
            data["username"] == "judge-иван-петров"
            and data["first_name"] == "Иван Петров"
        )
        assert data["is_staff"]
        assert anon.get(ME).json()["username"] == "judge-иван-петров"

    def test_judge_is_superuser_and_sees_admin(self, anon):
        judge(anon)
        user = get_user_model().objects.get(username="judge-иван-петров")
        assert user.is_staff and user.is_superuser
        assert not user.has_usable_password()
        assert anon.client.get("/admin/").status_code == 200

    def test_each_judge_gets_own_account(self, anon):
        judge(anon, "Иван")
        judge(ApiClient(Client()), "Мария")
        names = (
            get_user_model()
            .objects.filter(is_superuser=True)
            .values_list("username", flat=True)
        )
        assert sorted(names) == ["judge-иван", "judge-мария"]

    def test_same_name_returns_same_account(self, anon):
        first = judge(anon, "Иван").json()["id"]
        assert judge(ApiClient(Client()), " иван ").json()["id"] == first

    @pytest.mark.parametrize("name", ["", "   ", "!!!", "x" * 51])
    def test_rejects_bad_name(self, anon, name):
        assert judge(anon, name).status_code == 400
        assert anon.get(ME).status_code == 401

    def test_regular_user_with_same_username_is_not_promoted(self, anon):
        get_user_model().objects.create_user(
            username="judge-иван", email="i@example.com", password=PASSWORD
        )
        assert judge(anon, "Иван").status_code == 400
        assert not get_user_model().objects.get(username="judge-иван").is_staff

    def test_regular_user_is_not_staff(self, api):
        assert api.get(ME).json()["is_staff"] is False

    def test_disabled_by_setting(self, anon, settings):
        settings.JUDGE_LOGIN_ENABLED = False
        assert judge(anon).status_code == 403
        assert anon.get(ME).status_code == 401

    @pytest.mark.parametrize("password", [None, "", "wrong"])
    def test_rejects_wrong_or_missing_password(self, anon, password):
        body = {"name": "Иван"}
        if password is not None:
            body["password"] = password
        response = anon.post(JUDGE, body)
        assert response.status_code == 403
        assert anon.get(ME).status_code == 401
        assert not get_user_model().objects.filter(username="judge-иван").exists()

    def test_closed_when_password_not_configured(self, anon, settings):
        settings.JUDGE_LOGIN_PASSWORD = ""
        assert judge(anon).status_code == 403
        assert anon.get(ME).status_code == 401
        assert not get_user_model().objects.filter(is_staff=True).exists()


# ---------- Демо-данные для жюри ----------

TODAY = date(2026, 12, 15)


class TestSeedDemo:
    def test_fills_empty_account(self, owner):
        result = seed_demo(owner, today=TODAY)

        assert result == {"pets": 2, "weights": 32, "history": 15, "food": 7}
        assert sorted(Pet.objects.filter(owner=owner).values_list("name", flat=True)) == [
            "Барсик",
            "Бублик",
        ]
        # у каждого питомца есть медкарта и график веса за восемь месяцев
        for pet in owner.pets.all():
            assert pet.med_card is not None
            dates = list(pet.weight_entries.values_list("date", flat=True))
            assert len(dates) == 16
            assert dates == sorted(dates)
            assert dates[-1] == TODAY

    def test_contains_every_kind_of_reminder(self, owner):
        seed_demo(owner, today=TODAY)
        records = History.objects.filter(pet__owner=owner)

        assert records.filter(done=False, date=TODAY).exists(), "дело на сегодня"
        assert records.filter(done=False, date__gt=TODAY).exists(), "дело в будущем"
        assert records.filter(done=False, date__lt=TODAY).exists(), "просроченное дело"
        assert records.filter(done=True, next_date=TODAY + timedelta(days=1)).exists(), (
            "повтор по расписанию"
        )
        assert records.filter(done=True, vet_conclusion__gt="").exists()
        assert records.filter(done=False, time__isnull=False).exists()

    def test_creates_tamagochi_once(self, owner):
        seed_demo(owner, today=TODAY)
        Pet.objects.filter(owner=owner).delete()
        seed_demo(owner, today=TODAY)

        assert Tamagochi.objects.filter(owner=owner).count() == 1

    def test_does_not_duplicate_existing_data(self, owner):
        seed_demo(owner, today=TODAY)
        before = (
            Pet.objects.count(),
            WeightEntry.objects.count(),
            History.objects.count(),
            Food.objects.count(),
        )

        assert seed_demo(owner, today=TODAY) is None
        assert Pet.objects.count() == before[0]
        assert WeightEntry.objects.count() == before[1]
        assert History.objects.count() == before[2]
        assert Food.objects.count() == before[3]

    def test_leaves_other_users_untouched(self, owner, stranger):
        seed_demo(owner, today=TODAY)
        assert not Pet.objects.filter(owner=stranger).exists()


class TestSeedDemoCommand:
    def make_judge(self, name="Мария"):
        return get_user_model().objects.create(
            username=f"judge-{name}", email=f"judge-{name}@petpulse.local"
        )

    def test_fills_judge_accounts_by_default(self):
        user = self.make_judge()
        out = io.StringIO()

        call_command("seed_demo", stdout=out)

        assert Pet.objects.filter(owner=user).count() == 2
        assert "питомцев — 2" in out.getvalue()

    def test_user_option_fills_regular_account(self, owner):
        call_command("seed_demo", "--user", owner.username, stdout=io.StringIO())
        assert Pet.objects.filter(owner=owner).count() == 2

    def test_user_option_requires_existing_account(self):
        with pytest.raises(CommandError):
            call_command("seed_demo", "--user", "нет-такого", stdout=io.StringIO())

    def test_second_run_skips_filled_account(self):
        self.make_judge()
        call_command("seed_demo", stdout=io.StringIO())
        out = io.StringIO()

        call_command("seed_demo", stdout=out)

        assert "пропуск" in out.getvalue()
        assert Pet.objects.count() == 2

    def test_reset_replaces_data(self):
        user = self.make_judge()
        call_command("seed_demo", stdout=io.StringIO())
        Pet.objects.filter(owner=user).update(name="Старое имя")

        call_command("seed_demo", "--reset", stdout=io.StringIO())

        assert not Pet.objects.filter(owner=user, name="Старое имя").exists()
        assert Pet.objects.filter(owner=user).count() == 2
        assert Tamagochi.objects.filter(owner=user).count() == 1

    def test_without_judge_accounts_prints_hint(self):
        out = io.StringIO()
        call_command("seed_demo", stdout=out)
        assert "Аккаунтов жюри пока нет" in out.getvalue()


@pytest.mark.usefixtures("judge_password")
class TestJudgeDemoData:
    def test_judge_login_fills_new_account(self, anon):
        response = judge(anon, "Иван")

        assert response.status_code == 200
        user = get_user_model().objects.get(username="judge-иван")
        assert Pet.objects.filter(owner=user).count() == 2
        assert user.tamagochi.name == "Мурзик"

    def test_judge_login_fills_medical_passport_demo(self, anon):
        judge(anon, "Иван")
        user = get_user_model().objects.get(username="judge-иван")
        visit = History.objects.filter(
            pet__owner=user, type="Визит к ветеринару", done=True
        ).first()
        medicine = History.objects.filter(pet__owner=user, type="Препарат").first()

        assert visit and visit.clinic and visit.doctor
        assert visit.note and visit.vet_conclusion
        assert medicine and medicine.dosage
        assert all(pet.public_token for pet in Pet.objects.filter(owner=user))

    def test_judge_public_passport_shows_medical_details(self, anon):
        judge(anon, "Иван")
        user = get_user_model().objects.get(username="judge-иван")
        pet = Pet.objects.filter(owner=user).first()
        visit = History.objects.filter(
            pet=pet, type="Визит к ветеринару", done=True
        ).first()
        medicine = History.objects.filter(
            pet=pet, type="Препарат", done=True
        ).first()

        response = Client().get(reverse("pet_passport", args=[pet.public_token]))
        html = response.content.decode()

        assert response.status_code == 200
        assert visit.clinic in html
        assert visit.doctor in html
        assert medicine.dosage in html

    def test_repeated_login_keeps_account_and_data(self, anon):
        judge(anon, "Иван")
        user = get_user_model().objects.get(username="judge-иван")
        before = Pet.objects.filter(owner=user).count()

        judge(ApiClient(Client()), "Иван")

        assert Pet.objects.filter(owner=user).count() == before

    def test_regular_registration_stays_empty(self, anon):
        response = anon.post(
            "/user/auth/register",
            {
                "username": "новый",
                "email": "new@example.com",
                "password": PASSWORD,
            },
        )

        assert response.status_code == 201
        user = get_user_model().objects.get(username="новый")
        assert not Pet.objects.filter(owner=user).exists()


# ---------- Локализация RU/EN ----------

LANGUAGE_URL = "/user/auth/language"


@pytest.fixture
def collect_reminders():
    from main_api.management.commands.send_reminders import collect_reminders as fn

    return fn


class TestLanguageSwitch:
    def test_guest_switch_sets_cookie(self, anon):
        response = anon.post(LANGUAGE_URL, {"language": "en"})

        assert response.status_code == 200
        assert response.json() == {"language": "en"}
        assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"

    def test_switch_saves_user_language(self, api, owner):
        response = api.post(LANGUAGE_URL, {"language": "en"})

        assert response.status_code == 200
        assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"
        owner.refresh_from_db()
        assert owner.language == "en"
        assert api.get(ME).json()["language"] == "en"

    @pytest.mark.parametrize("language", ["de", "", None, 1])
    def test_rejects_unsupported_language(self, anon, language):
        response = anon.post(LANGUAGE_URL, {"language": language})

        assert response.status_code == 400
        assert response.json()["detail"] == "Язык не поддерживается."

    def test_invalid_json_in_english(self, anon):
        client = Client(HTTP_ACCEPT_LANGUAGE="en")
        response = client.post(
            LANGUAGE_URL,
            data="{not json",
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        assert response.status_code == 400
        assert response.json()["detail"] == "Invalid JSON."

    def test_register_in_english_saves_language(self):
        client = Client(HTTP_ACCEPT_LANGUAGE="en")
        response = client.post(
            REGISTER,
            data=json.dumps(register_body()),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        assert response.status_code == 201
        assert response.json()["language"] == "en"
        assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"
        assert get_user_model().objects.get(username="anna").language == "en"

    def test_me_sets_cookie_from_saved_language(self, owner):
        owner.language = "en"
        owner.save(update_fields=["language"])
        response = logged_in(owner).get(ME)

        assert response.json()["language"] == "en"
        assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"

    def test_login_switches_cookie_to_user_language(self, member):
        member.language = "en"
        member.save(update_fields=["language"])
        client = Client(HTTP_ACCEPT_LANGUAGE="ru")
        response = client.post(
            LOGIN,
            data=json.dumps({"login": "anna", "password": PASSWORD}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        assert response.status_code == 200
        assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"

    def test_judge_login_in_english_creates_english_account(self, judge_password):
        client = Client(HTTP_ACCEPT_LANGUAGE="en")
        response = client.post(
            JUDGE,
            data=json.dumps({"name": "John", "password": judge_password}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        assert response.status_code == 200
        assert response.json()["language"] == "en"
        user = get_user_model().objects.get(username="judge-john")
        assert user.language == "en"
        assert sorted(user.pets.values_list("name", flat=True)) == [
            "Barsik",
            "Bublik",
        ]


class TestLocalizedApi:
    def test_unauthorized_error_in_english_by_header(self):
        client = Client(HTTP_ACCEPT_LANGUAGE="en")
        response = client.get(MAIN, HTTP_ACCEPT="application/json")

        assert response.status_code == 401
        assert response.json()["detail"] == "Sign-in required."

    def test_error_in_english_by_cookie(self):
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        response = client.post(
            LOGIN,
            data=json.dumps({"login": "nobody", "password": "wrong"}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        assert response.status_code == 400
        assert response.json()["detail"] == "Invalid username or password."

    def test_template_language_and_switcher(self):
        ru = Client().get(MAIN).content.decode()
        assert 'window.PETPULSE_LANG = "ru"' in ru
        assert "Профессионально. Бережно. С любовью." in ru
        assert 'data-action="set-lang"' in ru
        assert "js/i18n.js" in ru

        en = Client(HTTP_ACCEPT_LANGUAGE="en").get(MAIN).content.decode()
        assert 'window.PETPULSE_LANG = "en"' in en
        assert "Professional. Gentle. With love." in en
        assert "Мои питомцы" not in en  # русских подписей в шаблоне не осталось

    def test_model_labels_follow_language(self):
        user_model = get_user_model()
        with translation.override("en"):
            assert str(History._meta.verbose_name) == "History entry"
            assert str(user_model._meta.get_field("language").verbose_name) == (
                "Interface language"
            )
            labels = dict(History._meta.get_field("type").choices)
            # значение для БД/API остаётся русским, переводится только подпись
            assert labels["Вакцинация"] == "Vaccination"
        # test Client оставляет активным язык последнего запроса, поэтому явно
        # переключаемся на русский
        with translation.override("ru"):
            assert str(History._meta.verbose_name) == "Запись истории"
            assert str(History._meta.get_field("type").choices[0][1]) == "Вакцинация"

    def test_demo_data_in_english(self, owner):
        with translation.override("en"):
            seed_demo(owner, today=TODAY)

        assert sorted(owner.pets.values_list("name", flat=True)) == [
            "Barsik",
            "Bublik",
        ]
        barsik = owner.pets.get(name="Barsik")
        assert barsik.species == "Кот"
        assert barsik.breed == "British Shorthair"
        assert "Comprehensive vaccination" in set(
            barsik.history.values_list("title", flat=True)
        )
        assert Food.objects.filter(pet=barsik, name="Boiled chicken").exists()
        assert owner.tamagochi.name == "Murzik"

    def test_reminders_in_user_language(self, collect_reminders):
        user_en = get_user_model().objects.create(
            username="enuser", email="en@example.com", language="en"
        )
        pet_en = Pet.objects.create(owner=user_en, name="Barsik")
        History.objects.create(pet=pet_en, title="Walk", date=TODAY)
        user_ru = get_user_model().objects.create(
            username="ruuser", email="ru@example.com"
        )
        pet_ru = Pet.objects.create(owner=user_ru, name="Барсик")
        History.objects.create(pet=pet_ru, title="Прогулка", date=TODAY)

        reminders = collect_reminders(TODAY)

        assert reminders[user_en] == ["Today: Walk (Barsik)"]
        assert reminders[user_ru] == ["Сегодня: Прогулка (Барсик)"]


# ---------- Часовые пояса и локальные напоминания ----------


class TestTimezoneReminders:
    def test_morning_collects_today_undone_tasks_with_time(self, collect_reminders):
        user = get_user_model().objects.create(
            username="rem-ru", email="rem-ru@example.com"
        )
        pet = Pet.objects.create(owner=user, name="Барсик")
        History.objects.create(pet=pet, title="Прогулка", date=TODAY)
        History.objects.create(
            pet=pet, title="Кормление", date=TODAY, time=dt_time(9, 30)
        )
        History.objects.create(pet=pet, title="Сделано", date=TODAY, done=True)
        History.objects.create(
            pet=pet, title="Завтра", date=TODAY + timedelta(days=1)
        )

        lines = collect_reminders(TODAY)

        assert sorted(lines[user]) == sorted(
            [
                "Сегодня: Прогулка (Барсик)",
                "Сегодня в 09:30: Кормление (Барсик)",
            ]
        )
        assert len(lines[user]) == 2

    def test_evening_collects_tomorrow_tasks_and_repeats(self, collect_reminders):
        tomorrow = TODAY + timedelta(days=1)
        user = get_user_model().objects.create(
            username="rem-ru", email="rem-ru@example.com"
        )
        pet = Pet.objects.create(owner=user, name="Барсик")
        History.objects.create(
            pet=pet,
            title="Завтрашний визит",
            date=tomorrow,
            time=dt_time(10, 0),
        )
        History.objects.create(
            pet=pet,
            title="Прививка",
            date=date(2026, 1, 1),
            done=True,
            next_date=tomorrow,
        )
        History.objects.create(pet=pet, title="Сегодня", date=TODAY)
        History.objects.create(
            pet=pet, title="Сделано завтра", date=tomorrow, done=True
        )
        History.objects.create(
            pet=pet,
            title="Другой повтор",
            date=date(2026, 1, 1),
            done=True,
            next_date=tomorrow + timedelta(days=1),
        )

        lines = collect_reminders(TODAY, "evening")

        assert sorted(lines[user]) == sorted(
            [
                "Завтра в 10:00: Завтрашний визит (Барсик)",
                "Завтра повторить: Прививка (Барсик)",
            ]
        )
        assert len(lines[user]) == 2

    def test_evening_in_english(self, collect_reminders):
        tomorrow = TODAY + timedelta(days=1)
        user = get_user_model().objects.create(
            username="rem-en", email="rem-en@example.com", language="en"
        )
        pet = Pet.objects.create(owner=user, name="Barsik")
        History.objects.create(pet=pet, title="Walk", date=tomorrow)
        History.objects.create(
            pet=pet,
            title="Vaccination",
            date=date(2026, 1, 1),
            done=True,
            next_date=tomorrow,
        )

        lines = collect_reminders(TODAY, "evening")

        assert sorted(lines[user]) == sorted(
            [
                "Tomorrow: Walk (Barsik)",
                "Repeat tomorrow: Vaccination (Barsik)",
            ]
        )

    def test_unknown_slot_raises(self, collect_reminders):
        with pytest.raises(ValueError):
            collect_reminders(TODAY, "night")

    def test_zone_falls_back_to_utc(self):
        assert reminders._user_zone("Europe/Moscow") == ZoneInfo("Europe/Moscow")
        assert reminders._user_zone(None) == ZoneInfo("UTC")
        assert reminders._user_zone("") == ZoneInfo("UTC")
        assert reminders._user_zone("Bad/Zone") == ZoneInfo("UTC")


class TestSendRemindersCommand:
    @pytest.fixture
    def push(self, monkeypatch):
        pushes = []
        monkeypatch.setattr(reminders, "push_enabled", lambda: True)
        monkeypatch.setattr(
            reminders,
            "send_push",
            lambda user, title, body, url: pushes.append((user, title, body, url))
            or 1,
        )
        return pushes

    def set_now(self, monkeypatch, now):
        monkeypatch.setattr(
            reminders, "timezone", SimpleNamespace(now=lambda: now)
        )

    def run_command(self, *args):
        out = io.StringIO()
        call_command("send_reminders", *args, stdout=out)
        return out.getvalue()

    def test_morning_sends_at_local_8_and_dedupes(self, owner, monkeypatch, push):
        self.set_now(
            monkeypatch, datetime(2026, 12, 16, 5, 0, tzinfo=dt_timezone.utc)
        )
        owner.timezone = "Europe/Moscow"
        owner.save()
        pet = Pet.objects.create(owner=owner, name="Барсик")
        History.objects.create(pet=pet, title="Прогулка", date=date(2026, 12, 16))

        out = self.run_command()

        assert len(push) == 1
        user, title, body, url = push[0]
        assert user == owner
        assert title == "PetPulse: напоминание"
        assert body == "Сегодня: Прогулка (Барсик)"
        assert url == "/user/#reminders"
        assert ReminderDispatch.objects.filter(
            user=owner, date=date(2026, 12, 16), slot="morning"
        ).exists()
        assert "Пользователей с напоминаниями: 1, отправлено push: 1" in out

        again = self.run_command()
        assert len(push) == 1
        assert ReminderDispatch.objects.filter(user=owner).count() == 1
        assert "отправлено push: 0" in again

    def test_evening_sends_at_local_20_for_tomorrow(self, owner, monkeypatch, push):
        self.set_now(
            monkeypatch, datetime(2026, 12, 16, 17, 0, tzinfo=dt_timezone.utc)
        )
        owner.timezone = "Europe/Moscow"
        owner.save()
        pet = Pet.objects.create(owner=owner, name="Барсик")
        History.objects.create(
            pet=pet, title="Осмотр", date=date(2026, 12, 17), time=dt_time(9, 0)
        )
        History.objects.create(
            pet=pet,
            title="Прививка",
            date=date(2026, 1, 1),
            done=True,
            next_date=date(2026, 12, 17),
        )

        self.run_command()

        assert len(push) == 1
        _, title, body, _ = push[0]
        assert title == "PetPulse: дел — 2"
        assert sorted(body.splitlines()) == sorted(
            [
                "Завтра в 09:00: Осмотр (Барсик)",
                "Завтра повторить: Прививка (Барсик)",
            ]
        )
        assert ReminderDispatch.objects.filter(
            user=owner, date=date(2026, 12, 16), slot="evening"
        ).exists()

    def test_only_users_at_their_local_slot_hour_receive(
        self, owner, stranger, monkeypatch, push
    ):
        self.set_now(
            monkeypatch, datetime(2026, 12, 16, 5, 0, tzinfo=dt_timezone.utc)
        )
        owner.timezone = "Europe/Moscow"  # 08:00 — утро
        owner.save()
        stranger.timezone = "UTC"  # 05:00 — не слот
        stranger.save()
        for user in (owner, stranger):
            pet = Pet.objects.create(owner=user, name="Питомец")
            History.objects.create(
                pet=pet, title="Дело", date=date(2026, 12, 16)
            )

        self.run_command()

        assert [user.username for user, *_ in push] == [owner.username]
        assert not ReminderDispatch.objects.filter(user=stranger).exists()

    def test_off_slot_hour_sends_nothing(self, owner, monkeypatch, push):
        self.set_now(
            monkeypatch, datetime(2026, 12, 16, 12, 0, tzinfo=dt_timezone.utc)
        )
        pet = Pet.objects.create(owner=owner, name="Барсик")
        History.objects.create(pet=pet, title="Прогулка", date=date(2026, 12, 16))

        out = self.run_command()

        assert push == []
        assert not ReminderDispatch.objects.exists()
        assert "отправлено push: 0" in out

    def test_dry_run_prints_without_sending_or_marking(self, owner, monkeypatch):
        self.set_now(
            monkeypatch, datetime(2026, 12, 16, 5, 0, tzinfo=dt_timezone.utc)
        )
        owner.timezone = "Europe/Moscow"
        owner.save()
        pet = Pet.objects.create(owner=owner, name="Барсик")
        History.objects.create(pet=pet, title="Прогулка", date=date(2026, 12, 16))
        monkeypatch.setattr(reminders, "push_enabled", lambda: False)

        out = self.run_command("--dry-run")

        assert owner.username in out
        assert "Сегодня: Прогулка (Барсик)" in out
        assert not ReminderDispatch.objects.exists()

    def test_push_disabled_without_dry_run(self, monkeypatch):
        monkeypatch.setattr(reminders, "push_enabled", lambda: False)
        out, err = io.StringIO(), io.StringIO()
        call_command("send_reminders", stdout=out, stderr=err)
        assert "VAPID-ключи не заданы, push выключен." in err.getvalue()
