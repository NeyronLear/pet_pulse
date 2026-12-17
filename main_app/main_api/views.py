"""Обработка запросов"""

import io
import json
import logging
import math
import time
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

import segno
from django import forms
from django.conf import settings
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import translation
from django.utils.crypto import constant_time_compare
from django.utils.dateparse import parse_date, parse_time
from django.utils.decorators import method_decorator
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import View

from .demo import seed_demo
from .models import (
    Food,
    History,
    MedCard,
    Pet,
    PushSubscription,
    Tamagochi,
    WeightEntry,
    validate_timezone,
)
from .passport_pdf import build_passport_pdf
from .push import push_enabled

logger = logging.getLogger(__name__)


def test(request: HttpRequest) -> HttpResponse:
    """Тестовая функция для CI/CD"""
    return HttpResponse(status=200)


# ---------- Общие утилиты ----------


def _wants_json(request: HttpRequest) -> bool:
    """fetch() из script.js всегда шлёт Accept: application/json,
    обычная навигация браузера — нет."""
    return "application/json" in request.headers.get("Accept", "")


def _body(request: HttpRequest) -> dict:
    """Разбирает JSON-тело запроса. Пустое тело — это пустой словарь,
    JSON не-объект ([], 1, "строка") — ValueError."""
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError("invalid json body") from error
    if not isinstance(data, dict):
        raise ValueError("json body is not an object")
    return data


def bad_request(message: str) -> JsonResponse:
    return JsonResponse({"detail": message}, status=400)


def _date(value):
    """Пустое значение — None; неверный формат или несуществующая дата — ValueError."""
    if not value:
        return None
    parsed = parse_date(value)  # сам бросает ValueError для 2026-02-30
    if parsed is None:
        raise ValueError("bad date")
    return parsed


def _time(value):
    """Пустое значение — None; неверный формат — ValueError."""
    if not value:
        return None
    parsed = parse_time(value)
    if parsed is None:
        raise ValueError("bad time")
    return parsed


def _current_language() -> str:
    """Активный язык запроса, если он есть в LANGUAGES, иначе русский."""
    code = translation.get_language()
    return code if code in dict(settings.LANGUAGES) else "ru"


def _set_language_cookie(response, language: str):
    """Ставит cookie языка: её читает LocaleMiddleware на следующих запросах."""
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        language,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        path="/",
        samesite="Lax",
        secure=settings.CSRF_COOKIE_SECURE,
    )
    return response


def unauthorized() -> JsonResponse:
    """app.js на любой 401 показывает экран входа."""
    return JsonResponse({"detail": _("Требуется вход.")}, status=401)


class LoginRequiredJsonMixin:
    """Пускает в API только вошедших пользователей, остальным — 401 в JSON
    (стандартный LoginRequiredMixin делает редирект, а fetch'у нужен код)."""

    def dispatch(self, request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated:
            return unauthorized()
        return super().dispatch(request, *args, **kwargs)


def _pet(request: HttpRequest, pet_id: int) -> Pet:
    """Питомец текущего пользователя; чужой или несуществующий — 404."""
    return get_object_or_404(Pet, pk=pet_id, owner=request.user)


def _negative_weight(weight) -> bool:
    """Модель не запрещает отрицательный вес, поэтому проверяем здесь.
    Нечисловое значение отсеет full_clean()."""
    try:
        return weight not in ("", None) and Decimal(str(weight)) < 0
    except InvalidOperation:
        return False


def _save(instance):
    """Проверяет модель (choices, длины, формат веса) и сохраняет.
    Возвращает ответ 400, если данные не прошли проверку, иначе None."""
    try:
        instance.full_clean()
    except ValidationError as error:
        return bad_request("; ".join(error.messages))
    instance.save()
    return None


# ---------- Сериализация моделей в JSON, который ждёт script.js ----------


def _iso(value):
    return value.isoformat() if value is not None else None


def pet_to_json(pet: Pet) -> dict:
    return {
        "id": pet.id,
        "name": pet.name,
        "species": pet.species,
        "breed": pet.breed,
        "birth_date": _iso(pet.birth_date),
        "photo": pet.photo.url if pet.photo else None,
        "public_token": str(pet.public_token),
    }


def history_to_json(record: History) -> dict:
    return {
        "id": record.id,
        "pet": record.pet_id,
        "type": record.type,
        "title": record.title,
        "date": _iso(record.date),
        "time": record.time.strftime("%H:%M:%S") if record.time else None,
        "clinic": record.clinic,
        "doctor": record.doctor,
        "dosage": record.dosage,
        "note": record.note,
        "vet_conclusion": record.vet_conclusion,
        "next_date": _iso(record.next_date),
        "done": record.done,
    }


def food_to_json(item: Food) -> dict:
    return {
        "id": item.id,
        "pet": item.pet_id,
        "name": item.name,
        "date": _iso(item.date),
        "status": item.status,
        "note": item.note,
        "preference": item.preference,
        "reaction": item.reaction,
    }


def medcard_to_json(card: MedCard) -> dict:
    return {
        "id": card.id,
        "pet": card.pet_id,
        "weight": str(card.weight) if card.weight is not None else None,
        "allergies": card.allergies,
        "chronic_conditions": card.chronic_conditions,
        "notes": card.notes,
    }


def tamagochi_to_json(pet: Tamagochi) -> dict:
    return {
        "id": pet.id,
        "name": pet.name,
        "type": pet.type,
    }


def weight_to_json(entry: WeightEntry) -> dict:
    return {
        "id": entry.id,
        "pet": entry.pet_id,
        "weight": str(entry.weight),
        "date": _iso(entry.date),
    }


# ---------- Главная страница + список питомцев (RESOURCES.pets.path === "/") ----------


@method_decorator(ensure_csrf_cookie, name="get")
class MainView(View):
    """GET отдаёт index.html обычному браузеру и список питомцев — fetch'у.
    POST/PUT — создание/обновление питомца (Pet). Страница открыта всем,
    API — только после входа."""

    def dispatch(self, request: HttpRequest, *args, **kwargs):
        is_page = request.method == "GET" and not _wants_json(request)
        if not is_page and not request.user.is_authenticated:
            return unauthorized()
        return super().dispatch(request, *args, **kwargs)

    def get(self, request: HttpRequest):
        if _wants_json(request):
            pets = Pet.objects.filter(owner=request.user).order_by("id")
            return JsonResponse([pet_to_json(pet) for pet in pets], safe=False)
        return render(request, "main_api/index.html")

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        name = (data.get("name") or "").strip()
        if not name:
            return bad_request(_("Имя питомца обязательно."))

        try:
            pet = Pet(
                owner=request.user,
                name=name,
                species=data.get("species") or "Кот",
                breed=data.get("breed") or "",
                birth_date=_date(data.get("birth_date")),
            )
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        return _save(pet) or JsonResponse(pet_to_json(pet), status=201)

    def put(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        pet = get_object_or_404(Pet, pk=data.get("id"), owner=request.user)
        name = (data.get("name") or "").strip()
        if not name:
            return bad_request(_("Имя питомца обязательно."))

        pet.name = name
        pet.species = data.get("species") or "Кот"
        pet.breed = data.get("breed") or ""
        try:
            pet.birth_date = _date(data.get("birth_date"))
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        return _save(pet) or JsonResponse(pet_to_json(pet))


# ---------- Фото питомца (/pet_photo/<pet_id>) ----------

PHOTO_MAX_SIZE = 10 * 1024 * 1024  # 10 МБ


class PetPhotoForm(forms.Form):
    """ImageField через Pillow проверяет, что файл — действительно картинка."""

    photo = forms.ImageField(
        error_messages={
            "required": _("Выберите фото."),
            "invalid_image": _("Файл не похож на изображение."),
        },
    )

    def clean_photo(self):
        photo = self.cleaned_data["photo"]
        if photo.size > PHOTO_MAX_SIZE:
            raise ValidationError(_("Фото должно быть не больше 5 МБ."))
        return photo


class PetPhotoView(LoginRequiredJsonMixin, View):
    """POST (multipart/form-data, поле photo) ставит или заменяет фото, DELETE убирает его.
    Оба отвечают питомцем целиком, как MainView."""

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        form = PetPhotoForm(files=request.FILES)
        if not form.is_valid():
            return bad_request("; ".join(form.errors["photo"]))
        # старый файл удаляем, чтобы в media не копились фото, на которые никто не ссылается
        pet.photo.delete(save=False)
        pet.photo = form.cleaned_data["photo"]
        pet.save(update_fields=["photo", "updated_at"])
        return JsonResponse(pet_to_json(pet))

    def delete(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        pet.photo.delete(save=False)
        pet.photo = None
        pet.save(update_fields=["photo", "updated_at"])
        return JsonResponse(pet_to_json(pet))


# ---------- Регистрация, вход и выход (/auth/...) ----------


def _clean_timezone(value):
    """Строка с именем IANA-зоны; пустое/нестроковое значение — None."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("bad timezone")
    return value.strip()


def user_to_json(user) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "phone": user.phone,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "date_joined": _iso(user.date_joined.date()),
        "is_staff": user.is_staff,
        "language": user.language,
        "timezone": user.timezone or "UTC",
    }


class RegisterView(View):
    """Создаёт пользователя и сразу выполняет вход."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        username = (data.get("username") or "").strip()
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        if not username or not email or not password:
            return bad_request(_("Логин, почта и пароль обязательны."))

        try:
            timezone = _clean_timezone(data.get("timezone")) or "UTC"
        except ValueError:
            return bad_request(_("Неизвестный часовой пояс."))

        user = get_user_model()(
            username=username,
            email=email,
            phone=(data.get("phone") or "").strip(),
            language=_current_language(),
            timezone=timezone,
        )
        try:
            # user передаём, чтобы пароль не был похож на логин или почту
            validate_password(password, user)
        except ValidationError as error:
            return bad_request(" ".join(error.messages))
        user.set_password(password)

        error = _save(user)
        if error:
            return error
        login(request, user)
        return _set_language_cookie(
            JsonResponse(user_to_json(user), status=201), user.language
        )


class LoginView(View):
    """Вход по логину или почте."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        identifier = (data.get("login") or "").strip()
        password = data.get("password") or ""
        if "@" in identifier:
            found = get_user_model().objects.filter(email__iexact=identifier).first()
            identifier = found.username if found else ""

        # authenticate сам не пускает неактивных пользователей
        user = authenticate(request, username=identifier, password=password)
        if user is None:
            return bad_request(_("Неверный логин или пароль."))
        login(request, user)
        return _set_language_cookie(JsonResponse(user_to_json(user)), user.language)


class JudgeLoginView(View):
    """Вход жюри по общему паролю из JUDGE_LOGIN_PASSWORD и любому имени:
    у каждого судьи свой аккаунт judge-<имя> с правами администратора,
    повторный вход с тем же именем — в тот же аккаунт.
    Выключается JUDGE_LOGIN_ENABLED=0; без заданного пароля закрыт."""

    def post(self, request: HttpRequest):
        if not settings.JUDGE_LOGIN_ENABLED:
            return JsonResponse({"detail": _("Вход для жюри отключён.")}, status=403)
        expected_password = settings.JUDGE_LOGIN_PASSWORD
        if not expected_password:
            logger.error("JUDGE_LOGIN_PASSWORD не задан — вход для жюри недоступен")
            return JsonResponse({"detail": _("Вход для жюри не настроен.")}, status=403)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        password = data.get("password")
        if not isinstance(password, str) or not constant_time_compare(
            password, expected_password
        ):
            return JsonResponse({"detail": _("Неверный пароль жюри.")}, status=403)

        name = (data.get("name") or "").strip()
        slug = slugify(name, allow_unicode=True)
        if not slug or len(name) > 50:
            return bad_request(_("Введите имя (до 50 символов)."))

        user, created = get_user_model().objects.get_or_create(
            username=f"judge-{slug}",
            defaults={
                "email": f"judge-{slug}@petpulse.local",
                "first_name": name,
                "language": _current_language(),
            },
        )
        if created:
            # у аккаунтов жюри нет пароля — по нему их и отличаем
            user.set_unusable_password()
        elif user.has_usable_password():
            # обычный пользователь с таким логином не должен стать админом
            return bad_request(_("Это имя занято, введите другое."))
        user.is_active = user.is_staff = user.is_superuser = True
        user.save()
        # Пустой аккаунт жюри заполняем демо-данными: на защите сразу видно,
        # как работают график веса, напоминания и питание. Сбой демо не должен
        # мешать входу, поэтому ошибку только логируем.
        try:
            seed_demo(user)
        except Exception:
            logger.exception("Не удалось заполнить демо-данные для %s", user.username)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return _set_language_cookie(JsonResponse(user_to_json(user)), user.language)


class LanguageView(View):
    """POST {"language": "ru" | "en"} — переключает язык интерфейса.

    Cookie читает LocaleMiddleware, а вошедшему пользователю язык сохраняется
    в User.language: по нему cron шлёт push на его языке. Доступно и гостю
    (переключатель виден в окне входа), поэтому без LoginRequiredJsonMixin."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))
        language = data.get("language")
        if language not in dict(settings.LANGUAGES):
            return bad_request(_("Язык не поддерживается."))
        if request.user.is_authenticated:
            request.user.language = language
            request.user.save(update_fields=["language"])
        translation.activate(language)
        response = JsonResponse({"language": language})
        return _set_language_cookie(response, language)


class LogoutView(View):
    """Выход. Только POST, чтобы выйти нельзя было простой ссылкой."""

    def post(self, request: HttpRequest):
        logout(request)
        return HttpResponse(status=204)


class MeView(LoginRequiredJsonMixin, View):
    """Текущий пользователь — app.js по нему решает, показывать ли экран входа.
    PUT — редактирование профиля (логин, почта, телефон, имя, фамилия, часовой пояс)."""

    def get(self, request: HttpRequest):
        return _set_language_cookie(
            JsonResponse(user_to_json(request.user)), request.user.language
        )

    def put(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        username = (data.get("username") or "").strip()
        email = (data.get("email") or "").strip().lower()
        if not username or not email:
            return bad_request(_("Логин и почта обязательны."))

        # меняем копию: если данные не пройдут проверку, request.user останется прежним
        user = get_user_model().objects.get(pk=request.user.pk)
        user.username = username
        user.email = email
        user.phone = (data.get("phone") or "").strip()
        user.first_name = (data.get("first_name") or "").strip()
        user.last_name = (data.get("last_name") or "").strip()
        if "timezone" in data:
            try:
                timezone = _clean_timezone(data.get("timezone"))
            except ValueError:
                timezone = None
            if not timezone:
                return bad_request(_("Неизвестный часовой пояс."))
            user.timezone = timezone
        try:
            # пароль не редактируется здесь, а у пользователей из createsuperuser/тестов он может быть пустым
            user.full_clean(exclude=["password"])
        except ValidationError as error:
            return bad_request("; ".join(error.messages))
        user.save()
        return JsonResponse(user_to_json(user))


class TimezoneView(LoginRequiredJsonMixin, View):
    """POST {"timezone": "Europe/Moscow"} — тихая автосинхронизация зоны браузера.
    Нужна после входа/регистрации, чтобы напоминания приходили в локальные 08:00 и 20:00."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))
        try:
            timezone = _clean_timezone(data.get("timezone"))
        except ValueError:
            timezone = None
        if not timezone:
            return bad_request(_("Неизвестный часовой пояс."))
        try:
            validate_timezone(timezone)
        except ValidationError as error:
            return bad_request("; ".join(error.messages))
        request.user.timezone = timezone
        request.user.save(update_fields=["timezone"])
        return JsonResponse({"timezone": timezone})


class PasswordView(LoginRequiredJsonMixin, View):
    """Смена пароля: нужен текущий пароль. Сессия после смены сохраняется."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        user = request.user
        old_password = data.get("old_password") or ""
        new_password = data.get("new_password") or ""
        if not user.check_password(old_password):
            return bad_request(_("Текущий пароль указан неверно."))
        if not new_password:
            return bad_request(_("Новый пароль обязателен."))
        try:
            validate_password(new_password, user)
        except ValidationError as error:
            return bad_request(" ".join(error.messages))
        user.set_password(new_password)
        user.save()
        # иначе Django разлогинит пользователя: хеш сессии зависит от пароля
        update_session_auth_hash(request, user)
        return HttpResponse(status=204)


# ---------- История / напоминания (RESOURCES.history.path === "/history/<pet_id>") ----------


class HistoryView(LoginRequiredJsonMixin, View):
    """CRUD записей History одного питомца.
    done=False — напоминание, done=True — запись здоровья (см. state в script.js)."""

    def get(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        records = History.objects.filter(pet_id=pet_id).order_by("date", "time")
        return JsonResponse([history_to_json(record) for record in records], safe=False)

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        title = (data.get("title") or "").strip()
        if not title or not data.get("date"):
            return bad_request(_("Название и дата обязательны."))

        try:
            record = History(
                pet=pet,
                type=data.get("type") or "Другое",
                title=title,
                date=_date(data.get("date")),
                time=_time(data.get("time")),
                clinic=(data.get("clinic") or "").strip(),
                doctor=(data.get("doctor") or "").strip(),
                dosage=(data.get("dosage") or "").strip(),
                note=data.get("note") or "",
                vet_conclusion=data.get("vet_conclusion") or "",
                next_date=_date(data.get("next_date")),
                done=bool(data.get("done", False)),
            )
        except ValueError:
            return bad_request(_("Неверный формат даты или времени."))
        return _save(record) or JsonResponse(history_to_json(record), status=201)

    def put(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        record = get_object_or_404(History, pk=data.get("id"), pet_id=pet_id)

        title = (data.get("title") or "").strip()
        if not title or not data.get("date"):
            return bad_request(_("Название и дата обязательны."))

        try:
            record.date = _date(data.get("date"))
            record.time = _time(data.get("time"))
            record.next_date = _date(data.get("next_date"))
        except ValueError:
            return bad_request(_("Неверный формат даты или времени."))
        record.type = data.get("type") or record.type
        record.title = title
        record.clinic = (data.get("clinic") or "").strip()
        record.doctor = (data.get("doctor") or "").strip()
        record.dosage = (data.get("dosage") or "").strip()
        record.note = data.get("note") or ""
        record.vet_conclusion = data.get("vet_conclusion") or record.vet_conclusion
        record.done = bool(data.get("done", record.done))
        return _save(record) or JsonResponse(history_to_json(record))

    def delete(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        record_id = request.GET.get("id")
        if not record_id or not record_id.isdigit():
            return bad_request(_("Не передан id записи."))
        record = get_object_or_404(History, pk=record_id, pet_id=pet_id)
        record.delete()
        return JsonResponse(None, safe=False, status=204)


# ---------- Медкарта (RESOURCES.medCards.path === "/med_card/<pet_id>") ----------


class MedcardView(LoginRequiredJsonMixin, View):
    """У питомца не более одной медкарты (OneToOne). Отсутствие карты — это 404,
    script.js ловит такую ошибку через ignoreNotFound и не считает её сбоем."""

    def get(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        try:
            card = MedCard.objects.get(pet_id=pet_id)
        except MedCard.DoesNotExist:
            return JsonResponse({"detail": _("Медкарта не найдена.")}, status=404)
        return JsonResponse(medcard_to_json(card))

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        if MedCard.objects.filter(pet_id=pet_id).exists():
            return bad_request(_("Медкарта уже существует, используйте обновление."))

        weight = data.get("weight")
        if _negative_weight(weight):
            return bad_request(_("Вес не может быть отрицательным."))
        card = MedCard(
            pet=pet,
            weight=weight if weight not in ("", None) else None,
            allergies=data.get("allergies") or "",
            chronic_conditions=data.get("chronic_conditions") or "",
            notes=data.get("notes") or "",
        )
        error = _save(card)
        if error:
            return error
        _remember_weight(pet, weight if weight not in ("", None) else None)
        return JsonResponse(medcard_to_json(card), status=201)

    def put(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        card = get_object_or_404(MedCard, pk=data.get("id"), pet_id=pet_id)
        weight = data.get("weight")
        if _negative_weight(weight):
            return bad_request(_("Вес не может быть отрицательным."))
        card.weight = weight if weight not in ("", None) else None
        card.allergies = data.get("allergies") or ""
        card.chronic_conditions = data.get("chronic_conditions") or ""
        card.notes = data.get("notes") or ""
        try:
            card.full_clean()
        except ValidationError as error:
            return bad_request("; ".join(error.messages))
        card.save()
        _remember_weight(card.pet, weight if weight not in ("", None) else None)
        return JsonResponse(medcard_to_json(card))

    def delete(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        card_id = request.GET.get("id")
        if not card_id or not card_id.isdigit():
            return bad_request(_("Не передан id записи."))
        card = get_object_or_404(MedCard, pk=card_id, pet_id=pet_id)
        card.delete()
        return JsonResponse(None, safe=False, status=204)


# ---------- Публичный QR-паспорт ----------


def _passport_qr_svg(url: str, scale: int = 5) -> str:
    """SVG с QR-кодом для публичного паспорта."""
    qr = segno.make(url, error="m")
    size, _ = qr.symbol_size(scale=scale, border=2)
    output = io.BytesIO()
    qr.save(
        output,
        kind="svg",
        scale=scale,
        border=2,
        dark="#235846",
        light="#ffffff",
    )
    svg = output.getvalue().decode("utf-8")
    svg = svg.split("?>", 1)[1].lstrip() if svg.startswith("<?xml") else svg
    # viewBox нужен, чтобы inline-SVG не обрезался при масштабировании.
    return svg.replace(
        "<svg ",
        f'<svg viewBox="0 0 {size} {size}" preserveAspectRatio="xMidYMid meet" '
        'shape-rendering="crispEdges" ',
        1,
    )


def _passport_url(request: HttpRequest, pet: Pet) -> str:
    return request.build_absolute_uri(reverse("pet_passport", args=[pet.public_token]))


def _public_passport_records(pet: Pet):
    records = History.objects.filter(pet=pet, done=True).order_by(
        "-date", "-time", "-id"
    )
    return {
        "visits": records.filter(type="Визит к ветеринару")[:6],
        "medications": records.filter(type="Препарат")[:10],
        "prevention": records.filter(type__in=["Вакцинация", "Обработка"])[:6],
    }


def _client_ip(request: HttpRequest) -> str:
    """IP клиента за nginx (X-Real-IP), иначе адрес TCP-соединения."""
    real_ip = (request.headers.get("X-Real-IP") or "").strip()
    if real_ip:
        return real_ip
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()


def _check_rate_limit(key: str, limit: int, window: int) -> int | None:
    """Фиксированное окно в общем кэше. Возвращает Retry-After, если лимит исчерпан."""
    now = time.time()
    fresh = {"count": 1, "expires": now + window}
    if cache.add(key, fresh, timeout=window):
        state = fresh
    else:
        state = cache.get(key)
        if not state or state.get("expires", 0) <= now:
            state = fresh
            cache.set(key, state, timeout=window)
        else:
            state["count"] += 1
            remaining = max(1, math.ceil(state["expires"] - now))
            cache.set(key, state, timeout=remaining)
    if state["count"] > limit:
        return max(1, math.ceil(state["expires"] - now))
    return None


def _passport_rate_limited(request: HttpRequest, token) -> HttpResponse | None:
    """Лимит на IP (защита от перебора) и на токен (защита ссылки от перегрузки)."""
    window = settings.PASSPORT_RATE_WINDOW
    retry_after = _check_rate_limit(
        f"passport:ip:{_client_ip(request)}",
        settings.PASSPORT_RATE_LIMIT_IP,
        window,
    )
    if retry_after is None and token is not None:
        retry_after = _check_rate_limit(
            f"passport:token:{token}",
            settings.PASSPORT_RATE_LIMIT_TOKEN,
            window,
        )
    if retry_after is None:
        return None
    response = JsonResponse(
        {"detail": _("Слишком много запросов. Попробуйте позже.")}, status=429
    )
    response["Retry-After"] = str(retry_after)
    return response


def _apply_public_passport_headers(response: HttpResponse) -> HttpResponse:
    """Заголовки публичного паспорта: не индексировать, не кэшировать, не сниффить."""
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Referrer-Policy"] = "no-referrer"
    return response


class PublicPassportMixin:
    """Общий вход публичных вьюх паспорта: лимит запросов + защитные заголовки."""

    def dispatch(self, request: HttpRequest, *args, **kwargs):
        limited = _passport_rate_limited(request, kwargs.get("token"))
        if limited is not None:
            return _apply_public_passport_headers(limited)
        response = super().dispatch(request, *args, **kwargs)
        return _apply_public_passport_headers(response)


class PetPassportView(PublicPassportMixin, View):
    """Публичный медпаспорт питомца по токену."""

    def get(self, request: HttpRequest, token):
        pet = get_object_or_404(
            Pet.objects.select_related("owner"), public_token=token
        )
        medcard = MedCard.objects.filter(pet=pet).first()
        public_url = _passport_url(request, pet)
        return render(
            request,
            "main_api/passport.html",
            {
                "pet": pet,
                "owner_name": pet.owner.get_full_name().strip(),
                "medcard": medcard,
                "species_label": _(pet.species),
                "public_url": public_url,
                "qr_svg": _passport_qr_svg(public_url),
                **_public_passport_records(pet),
            },
        )


class PetPassportQrView(PublicPassportMixin, View):
    """SVG с QR-кодом публичного паспорта."""

    def get(self, request: HttpRequest, token):
        pet = get_object_or_404(Pet, public_token=token)
        return HttpResponse(
            _passport_qr_svg(_passport_url(request, pet), scale=6),
            content_type="image/svg+xml",
        )


class PetPassportPdfView(PublicPassportMixin, View):
    """PDF-версия публичного паспорта — те же безопасные данные, что в HTML."""

    def get(self, request: HttpRequest, token):
        pet = get_object_or_404(
            Pet.objects.select_related("owner"), public_token=token
        )
        medcard = MedCard.objects.filter(pet=pet).first()
        records = _public_passport_records(pet)
        pdf = build_passport_pdf(
            pet=pet,
            owner_name=pet.owner.get_full_name().strip(),
            medcard=medcard,
            visits=records["visits"],
            medications=records["medications"],
            prevention=records["prevention"],
            public_url=_passport_url(request, pet),
            species_label=_(pet.species),
        )
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="pet-passport.pdf"'
        return response


class PetPassportRotateView(LoginRequiredJsonMixin, View):
    """POST — перевыпускает токен публичного паспорта: старая ссылка/QR/PDF гаснут."""

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        pet.public_token = uuid.uuid4()
        pet.save(update_fields=["public_token", "updated_at"])
        return JsonResponse(pet_to_json(pet))


# ---------- Замеры веса (RESOURCES.weights.path === "/weight/<pet_id>") ----------


def _remember_weight(pet: Pet, weight):
    """Сохранённый в медкарте вес — это замер на день сохранения:
    он же попадает в график динамики веса (один замер на дату)."""
    if weight in ("", None):
        return
    WeightEntry.objects.update_or_create(
        pet=pet,
        date=date.today(),
        defaults={"weight": weight},
    )


class WeightView(LoginRequiredJsonMixin, View):
    """CRUD замеров веса одного питомца — данные для графика динамики."""

    def get(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        entries = WeightEntry.objects.filter(pet_id=pet_id).order_by("date", "id")
        return JsonResponse([weight_to_json(entry) for entry in entries], safe=False)

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        if not data.get("weight") or not data.get("date"):
            return bad_request(_("Дата и вес обязательны."))
        if _negative_weight(data.get("weight")):
            return bad_request(_("Вес не может быть отрицательным."))

        try:
            # число из JSON (4.95) у Decimal даёт длинный хвост, поэтому вес — всегда строка
            entry = WeightEntry(
                pet=pet, weight=str(data.get("weight")), date=_date(data.get("date"))
            )
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        return _save(entry) or JsonResponse(weight_to_json(entry), status=201)

    def put(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        entry = get_object_or_404(WeightEntry, pk=data.get("id"), pet_id=pet_id)
        if not data.get("weight"):
            return bad_request(_("Вес обязателен."))
        if _negative_weight(data.get("weight")):
            return bad_request(_("Вес не может быть отрицательным."))
        entry.weight = str(data.get("weight"))
        try:
            entry.date = _date(data.get("date"))
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        return _save(entry) or JsonResponse(weight_to_json(entry))

    def delete(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        entry_id = request.GET.get("id")
        if not entry_id or not entry_id.isdigit():
            return bad_request(_("Не передан id записи."))
        entry = get_object_or_404(WeightEntry, pk=entry_id, pet_id=pet_id)
        entry.delete()
        return JsonResponse(None, safe=False, status=204)


# ---------- Питание (RESOURCES.food.path === "/food/<pet_id>") ----------


class FoodView(LoginRequiredJsonMixin, View):
    """CRUD записей Food одного питомца."""

    def get(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        items = Food.objects.filter(pet_id=pet_id).order_by("date")
        return JsonResponse([food_to_json(item) for item in items], safe=False)

    def post(self, request: HttpRequest, pet_id: int):
        pet = _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        name = (data.get("name") or "").strip()
        if not name or not data.get("date"):
            return bad_request(_("Название и дата обязательны."))

        try:
            item = Food(
                pet=pet,
                name=name,
                date=_date(data.get("date")),
                status=data.get("status") or "Наблюдать",
                note=data.get("note") or "",
                preference=data.get("preference") or "",
                reaction=data.get("reaction") or "",
            )
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        return _save(item) or JsonResponse(food_to_json(item), status=201)

    def put(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        item = get_object_or_404(Food, pk=data.get("id"), pet_id=pet_id)

        name = (data.get("name") or "").strip()
        if not name or not data.get("date"):
            return bad_request(_("Название и дата обязательны."))

        try:
            item.date = _date(data.get("date"))
        except ValueError:
            return bad_request(_("Неверный формат даты."))
        item.name = name
        item.status = data.get("status") or item.status
        item.note = data.get("note") or ""
        item.preference = data.get("preference") or item.preference
        item.reaction = data.get("reaction") or item.reaction
        return _save(item) or JsonResponse(food_to_json(item))

    def delete(self, request: HttpRequest, pet_id: int):
        _pet(request, pet_id)
        item_id = request.GET.get("id")
        if not item_id or not item_id.isdigit():
            return bad_request(_("Не передан id записи."))
        item = get_object_or_404(Food, pk=item_id, pet_id=pet_id)
        item.delete()
        return JsonResponse(None, safe=False, status=204)


# ---------- Тамагочи (tamagochi.path === "/tamagochi") ----------


class TamagochiView(LoginRequiredJsonMixin, View):
    """У пользователя не более одного тамагочи (OneToOne), поэтому id не нужен.
    Отсутствие тамагочи — это 404, как у медкарты."""

    def get(self, request: HttpRequest):
        try:
            pet = Tamagochi.objects.get(owner=request.user)
        except Tamagochi.DoesNotExist:
            return JsonResponse({"detail": _("Тамагочи не найден.")}, status=404)
        return JsonResponse(tamagochi_to_json(pet))

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        if Tamagochi.objects.filter(owner=request.user).exists():
            return bad_request(_("Тамагочи уже существует, используйте обновление."))

        name = (data.get("name") or "").strip()
        if not name:
            return bad_request(_("Имя тамагочи обязательно."))
        pet = Tamagochi(owner=request.user, name=name, type=data.get("type") or "dog")
        return _save(pet) or JsonResponse(tamagochi_to_json(pet), status=201)

    def put(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        pet = get_object_or_404(Tamagochi, owner=request.user)
        name = (data.get("name") or "").strip()
        if not name:
            return bad_request(_("Имя тамагочи обязательно."))
        pet.name = name
        pet.type = data.get("type") or pet.type
        return _save(pet) or JsonResponse(tamagochi_to_json(pet))

    def delete(self, request: HttpRequest):
        get_object_or_404(Tamagochi, owner=request.user).delete()
        return JsonResponse(None, safe=False, status=204)


# ---------- Push-уведомления (/push/...) ----------


def service_worker(request: HttpRequest) -> HttpResponse:
    """Service worker должен лежать не глубже страниц, которыми управляет:
    из /static/js/ он не увидел бы /user/. Поэтому отдаём его по адресу /user/sw.js."""
    response = render(request, "main_api/sw.js", content_type="application/javascript")
    # браузер должен сразу видеть новую версию воркера
    response["Cache-Control"] = "no-cache"
    return response


class PushKeyView(LoginRequiredJsonMixin, View):
    """Публичный VAPID-ключ для pushManager.subscribe(). Пустой ключ — push выключен."""

    def get(self, request: HttpRequest):
        key = settings.VAPID_PUBLIC_KEY if push_enabled() else ""
        return JsonResponse({"public_key": key})


class PushSubscribeView(LoginRequiredJsonMixin, View):
    """POST — сохранить подписку браузера (JSON из PushSubscription.toJSON()),
    DELETE — удалить её по endpoint (при отписке и выходе из аккаунта)."""

    def post(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))

        endpoint = data.get("endpoint") or ""
        keys = data.get("keys") or {}
        if not endpoint or not keys.get("p256dh") or not keys.get("auth"):
            return bad_request(_("Неполные данные подписки."))

        # endpoint уникален: если в этом браузере раньше входил другой
        # пользователь, подписка переходит к текущему
        subscription = PushSubscription.objects.filter(endpoint=endpoint).first()
        created = subscription is None
        if created:
            subscription = PushSubscription(endpoint=endpoint)
        subscription.user = request.user
        subscription.p256dh = keys["p256dh"]
        subscription.auth = keys["auth"]
        return _save(subscription) or HttpResponse(status=201 if created else 204)

    def delete(self, request: HttpRequest):
        try:
            data = _body(request)
        except ValueError:
            return bad_request(_("Некорректный JSON."))
        PushSubscription.objects.filter(
            user=request.user, endpoint=data.get("endpoint") or ""
        ).delete()
        return HttpResponse(status=204)
