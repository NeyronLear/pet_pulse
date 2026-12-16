"""Модели БД приложения"""

import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


def validate_timezone(value: str):
    """Проверяет, что значение — известный IANA-часовой пояс (Europe/Moscow, UTC)."""
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValidationError(_("Неизвестный часовой пояс."))


class UsernameValidator(UnicodeUsernameValidator):
    """Как стандартный, но без «@»: LoginView по нему отличает почту от логина."""

    regex = r"^[\w.+-]+\Z"
    message = _("Логин может содержать только буквы, цифры и символы . + - _.")


class User(AbstractUser):
    """Пользователь — владелец питомцев.
    Почта обязательна и уникальна: по ней тоже можно войти."""

    LANGUAGE_CHOICES = (
        ("ru", "Русский"),
        ("en", "English"),
    )

    username = models.CharField(
        _("Логин"),
        max_length=150,
        unique=True,
        validators=[UsernameValidator()],
        error_messages={"unique": _("Пользователь с таким логином уже существует.")},
    )
    email = models.EmailField(
        _("Почта"),
        unique=True,
        error_messages={"unique": _("Пользователь с такой почтой уже существует.")},
    )
    phone = models.CharField(_("Телефон"), max_length=20, blank=True)
    avatar = models.ImageField(_("Аватар"), upload_to="users/", blank=True, null=True)
    # выбранный язык интерфейса; храним для push-рассылки (cron не знает cookie браузера)
    language = models.CharField(
        _("Язык интерфейса"),
        max_length=2,
        choices=LANGUAGE_CHOICES,
        default="ru",
    )
    # IANA-зона (например, Europe/Moscow): по ней send_reminders понимает,
    # когда у пользователя локальные 08:00 и 20:00.
    timezone = models.CharField(
        _("Часовой пояс"),
        max_length=64,
        default="UTC",
        validators=[validate_timezone],
    )

    class Meta:
        verbose_name = _("Пользователь")
        verbose_name_plural = _("Пользователи")

    def __str__(self):
        return str(self.username)


class Pet(models.Model):
    """Карточка питомца."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pets",
        verbose_name=_("Владелец"),
    )
    name = models.CharField(_("Имя"), max_length=100)
    species = models.CharField(_("Вид"), max_length=50, default="Кот")
    breed = models.CharField(_("Порода"), max_length=100, blank=True)
    birth_date = models.DateField(_("Дата рождения"), null=True, blank=True)
    photo = models.ImageField(_("Фото"), upload_to="pets/", blank=True, null=True)
    public_token = models.UUIDField(
        _("Токен публичного паспорта"),
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        verbose_name = _("Питомец")
        verbose_name_plural = _("Питомцы")

    def __str__(self):
        return str(self.name)


class MedCard(models.Model):
    """Медицинская карта питомца."""

    pet = models.OneToOneField(
        Pet,
        on_delete=models.CASCADE,
        related_name="med_card",
        verbose_name=_("Питомец"),
    )
    weight = models.DecimalField(
        _("Вес, кг"),
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    allergies = models.TextField(_("Аллергии"), blank=True)
    chronic_conditions = models.TextField(_("Хронические заболевания"), blank=True)
    notes = models.TextField(_("Заметки"), blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Медкарта")
        verbose_name_plural = _("Медкарты")

    def __str__(self):
        return _("Медкарта: %(pet)s") % {"pet": self.pet.name}


class WeightEntry(models.Model):
    """Замер веса питомца: точки для графика динамики веса в медкарте."""

    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name="weight_entries",
        verbose_name=_("Питомец"),
    )
    weight = models.DecimalField(_("Вес, кг"), max_digits=6, decimal_places=2)
    date = models.DateField(_("Дата замера"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "id"]
        verbose_name = _("Замер веса")
        verbose_name_plural = _("Замеры веса")

    def __str__(self):
        return _("%(pet)s: %(weight)s кг") % {
            "pet": self.pet.name,
            "weight": self.weight,
        }


class History(models.Model):
    """История здоровья / процедур / напоминаний."""

    # Первое значение — то, что хранится в БД и приходит в API, поэтому оно
    # не переводится; переводится только подпись для админки и форм.
    TYPE_CHOICES = (
        ("Вакцинация", _("Вакцинация")),
        ("Обработка", _("Обработка от паразитов")),
        ("Визит к ветеринару", _("Визит к ветеринару")),
        ("Измерение", _("Измерение")),
        ("Препарат", _("Препарат")),
        ("Другое", _("Другое")),
    )

    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name="history",
        verbose_name=_("Питомец"),
    )
    type = models.CharField(
        _("Тип"),
        max_length=30,
        choices=TYPE_CHOICES,
        default="Другое",
    )
    title = models.CharField(_("Название"), max_length=200)
    date = models.DateField(_("Дата"))
    time = models.TimeField(_("Время"), null=True, blank=True)
    clinic = models.CharField(_("Клиника"), max_length=200, blank=True)
    doctor = models.CharField(_("Врач"), max_length=150, blank=True)
    dosage = models.CharField(_("Дозировка / схема"), max_length=200, blank=True)
    note = models.TextField(_("Повод обращения и наблюдения"), blank=True)
    vet_conclusion = models.TextField(_("Что сделано и заключение"), blank=True)
    next_date = models.DateField(_("Следующая дата"), null=True, blank=True)
    done = models.BooleanField(_("Выполнено"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _("Запись истории")
        verbose_name_plural = _("История")

    def __str__(self):
        return f"{self.pet.name}: {self.title}"


class Food(models.Model):
    """Запись о питании."""

    STATUS_CHOICES = (
        ("Наблюдать", _("Наблюдать")),
        ("Подошло", _("Подошло")),
        ("Не подошло", _("Не подошло")),
    )
    PREFERENCE_CHOICES = (
        ("Понравилось", _("Понравилось")),
        ("Не понравилось", _("Не понравилось")),
    )

    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name="food",
        verbose_name=_("Питомец"),
    )
    name = models.CharField(_("Название корма"), max_length=200)
    date = models.DateField(_("Дата"))
    preference = models.CharField(
        _("Предпочтение"),
        max_length=20,
        choices=PREFERENCE_CHOICES,
        blank=True,
    )
    status = models.CharField(
        _("Переносимость"),
        max_length=20,
        choices=STATUS_CHOICES,
        default="Наблюдать",
    )
    reaction = models.TextField(_("Нежелательные реакции"), blank=True)
    note = models.TextField(_("Заметки"), blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _("Корм")
        verbose_name_plural = _("Питание")

    def __str__(self):
        return f"{self.pet.name}: {self.name}"


class PushSubscription(models.Model):
    """Подписка браузера на web push. У пользователя их может быть несколько:
    по одной на каждый браузер или устройство."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
        verbose_name=_("Пользователь"),
    )
    # адрес push-сервиса браузера, уникален для каждой подписки
    endpoint = models.URLField(_("Адрес подписки"), max_length=1000, unique=True)
    p256dh = models.CharField(_("Ключ p256dh"), max_length=200)
    auth = models.CharField(_("Ключ auth"), max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Push-подписка")
        verbose_name_plural = _("Push-подписки")

    def __str__(self):
        return f"{self.user}: {self.endpoint[:50]}"


class ReminderDispatch(models.Model):
    """Отметка об уже отправленной сводке: один слот в локальный день пользователя.
    Защищает от повторной отправки, если cron или ручной запуск сработал ещё раз."""

    SLOT_CHOICES = (
        ("morning", _("Утро")),
        ("evening", _("Вечер")),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reminder_dispatches",
        verbose_name=_("Пользователь"),
    )
    date = models.DateField(_("Локальная дата"))
    slot = models.CharField(_("Слот"), max_length=10, choices=SLOT_CHOICES)
    sent_at = models.DateTimeField(_("Отправлено"), auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "date", "slot"],
                name="unique_reminder_dispatch_slot",
            )
        ]
        verbose_name = _("Отправленное напоминание")
        verbose_name_plural = _("Отправленные напоминания")

    def __str__(self):
        return f"{self.user}: {self.date} ({self.slot})"


class Tamagochi(models.Model):
    """Виртуальный питомец, который гуляет по сайту. У пользователя не больше одного.
    Положение на экране зависит от размера окна, поэтому хранится в браузере."""

    TYPE_CHOICES = (
        ("dog", _("Собака")),
        ("cat", _("Кот")),
    )

    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tamagochi",
        verbose_name=_("Владелец"),
    )
    name = models.CharField(_("Имя"), max_length=20)
    type = models.CharField(
        _("Тип"), max_length=3, choices=TYPE_CHOICES, default="dog"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Тамагочи")
        verbose_name_plural = _("Тамагочи")

    def __str__(self):
        return str(self.name)
