"""Демонстрационные данные для входа жюри.

Жюри не должно видеть пустые экраны: аккаунт жюри сразу получает двух
питомцев с медкартой, графиком веса за восемь месяцев, историей процедур
и питанием. Даты считаются от сегодняшнего дня, поэтому в демо всегда есть
дела на сегодня и завтра, просроченное напоминание и повторная обработка
по расписанию.
"""

from datetime import time, timedelta
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Food, History, MedCard, Pet, Tamagochi, WeightEntry

# (сколько дней назад, вес в кг) — 16 замеров примерно за восемь месяцев
CAT_WEIGHTS = [
    (225, "6.10"),
    (210, "6.18"),
    (195, "6.25"),
    (180, "6.22"),
    (165, "6.31"),
    (150, "6.38"),
    (135, "6.35"),
    (120, "6.42"),
    (105, "6.50"),
    (90, "6.47"),
    (75, "6.55"),
    (60, "6.61"),
    (45, "6.58"),
    (30, "6.66"),
    (15, "6.72"),
    (0, "6.80"),
]
DOG_WEIGHTS = [
    (225, "11.40"),
    (210, "11.52"),
    (195, "11.61"),
    (180, "11.58"),
    (165, "11.70"),
    (150, "11.83"),
    (135, "11.79"),
    (120, "11.94"),
    (105, "12.05"),
    (90, "12.02"),
    (75, "12.16"),
    (60, "12.24"),
    (45, "12.20"),
    (30, "12.38"),
    (15, "12.47"),
    (0, "12.60"),
]


def _create_history(pet: Pet, today, records: list) -> None:
    """records — словари с полями History; смещение в днях считается от сегодня."""
    for record in records:
        History.objects.create(
            pet=pet,
            # type — значение из TYPE_CHOICES (хранится по-русски), а заголовок,
            # заметки и заключение — свободный текст, его переводим.
            type=record.get("type", "Другое"),
            title=_(record["title"]),
            date=today + timedelta(days=record["offset"]),
            time=record.get("time"),
            clinic=_(record.get("clinic", "")),
            doctor=_(record.get("doctor", "")),
            dosage=_(record.get("dosage", "")),
            note=_(record.get("note", "")),
            vet_conclusion=_(record.get("conclusion", "")),
            next_date=(
                today + timedelta(days=record["next_offset"])
                if "next_offset" in record
                else None
            ),
            done=record.get("done", True),
        )


def _create_food(pet: Pet, today, items: list) -> None:
    for item in items:
        Food.objects.create(
            pet=pet,
            name=_(item["name"]),
            date=today - timedelta(days=item["days_ago"]),
            preference=item.get("preference", ""),
            status=item.get("status", "Наблюдать"),
            reaction=_(item.get("reaction", "")),
            note=_(item.get("note", "")),
        )


def _create_pet(owner, today, spec: dict) -> Pet:
    pet = Pet.objects.create(
        owner=owner,
        name=_(spec["name"]),
        species=spec["species"],
        breed=_(spec["breed"]),
        birth_date=today - timedelta(days=spec["age_days"]),
    )
    card = spec["card"]
    MedCard.objects.create(
        pet=pet,
        weight=card["weight"],
        allergies=_(card["allergies"]),
        chronic_conditions=_(card["chronic_conditions"]),
        notes=_(card["notes"]),
    )
    WeightEntry.objects.bulk_create(
        [
            WeightEntry(
                pet=pet,
                weight=Decimal(weight),
                date=today - timedelta(days=days_ago),
            )
            for days_ago, weight in spec["weights"]
        ]
    )
    _create_history(pet, today, spec["history"])
    _create_food(pet, today, spec["food"])
    return pet


def seed_demo(user, today=None) -> dict | None:
    """Заполняет аккаунт демо-данными. None — данные уже были, ничего не меняли."""
    today = today or timezone.localdate()
    if user.pets.exists():
        return None

    _create_pet(
        user,
        today,
        {
            "name": "Барсик",
            "species": "Кот",
            "breed": "Британская короткошёрстная",
            "age_days": 365 * 4 + 70,
            "card": {
                "weight": Decimal("6.80"),
                "allergies": "Курица",
                "chronic_conditions": "Хронический гастрит",
                "notes": "Склонность к набору веса: следим за порциями.",
            },
            "weights": CAT_WEIGHTS,
            "history": [
                {
                    "offset": -320,
                    "type": "Вакцинация",
                    "title": "Комплексная вакцинация",
                    "conclusion": "Прививка перенесена хорошо.",
                    "next_offset": 45,
                },
                {
                    "offset": -240,
                    "type": "Обработка",
                    "title": "Обработка от блох и клещей",
                    "next_offset": 1,
                },
                {
                    "offset": -150,
                    "type": "Визит к ветеринару",
                    "title": "Плановый осмотр",
                    "clinic": "Ветклиника «Зелёный кот»",
                    "doctor": "Анна Смирнова",
                    "note": "Вес 6,4 кг.",
                    "conclusion": "Зубы в порядке, рекомендована диета.",
                },
                {
                    "offset": -60,
                    "type": "Препарат",
                    "title": "Витамины для шерсти",
                    "dosage": "1 таблетка в день, 30 дней",
                    "note": "Курс для блеска шерсти.",
                    "conclusion": "Шерсть стала мягче, побочных эффектов нет.",
                },
                {
                    "offset": -15,
                    "type": "Измерение",
                    "title": "Контрольное взвешивание",
                    "note": "Вес 6,7 кг.",
                },
                {
                    "offset": 0,
                    "type": "Визит к ветеринару",
                    "title": "Плановый осмотр",
                    "time": time(18, 30),
                    "note": "Взять медкарту и результаты анализов.",
                    "done": False,
                },
                {
                    "offset": 14,
                    "type": "Вакцинация",
                    "title": "Ревакцинация",
                    "time": time(10, 30),
                    "done": False,
                },
                {
                    "offset": -5,
                    "type": "Обработка",
                    "title": "Обработка от глистов",
                    "done": False,
                },
            ],
            "food": [
                {
                    "days_ago": 150,
                    "name": "Royal Canin Indoor",
                    "status": "Подошло",
                    "preference": "Понравилось",
                    "note": "Подходит для кастрированных котов.",
                },
                {
                    "days_ago": 90,
                    "name": "Perfect Fit мокрый корм",
                    "status": "Подошло",
                    "preference": "Понравилось",
                },
                {
                    "days_ago": 40,
                    "name": "Отварная курица",
                    "status": "Не подошло",
                    "preference": "Понравилось",
                    "reaction": "Расстройство пищеварения",
                    "note": "Больше не давать.",
                },
                {
                    "days_ago": 10,
                    "name": "Паштет из индейки",
                    "status": "Наблюдать",
                    "preference": "Понравилось",
                    "note": "Следим за реакцией.",
                },
            ],
        },
    )

    _create_pet(
        user,
        today,
        {
            "name": "Бублик",
            "species": "Собака",
            "breed": "Корги",
            "age_days": 365 * 2 + 200,
            "card": {
                "weight": Decimal("12.60"),
                "allergies": "Курица, куриное яйцо",
                "chronic_conditions": "Дисплазия тазобедренного сустава, 1 степень",
                "notes": "Две прогулки в день, не меньше 40 минут каждая.",
            },
            "weights": DOG_WEIGHTS,
            "history": [
                {
                    "offset": -200,
                    "type": "Вакцинация",
                    "title": "Прививка от бешенства",
                    "next_offset": 165,
                },
                {
                    "offset": -120,
                    "type": "Обработка",
                    "title": "Обработка от клещей",
                    "next_offset": 30,
                },
                {
                    "offset": -90,
                    "type": "Визит к ветеринару",
                    "title": "Осмотр ортопеда",
                    "clinic": "Клиника «Добрый доктор»",
                    "doctor": "Игорь Лебедев",
                    "note": "Хромает после долгой прогулки.",
                    "conclusion": "Дисплазия 1 степени, операция пока не нужна.",
                },
                {
                    "offset": -20,
                    "type": "Препарат",
                    "title": "Хондропротекторы",
                    "dosage": "1 жевательная таблетка утром",
                    "note": "Курс 2 месяца для поддержки суставов.",
                    "conclusion": "Стал увереннее опираться на лапу.",
                },
                {
                    "offset": -7,
                    "type": "Измерение",
                    "title": "Контрольное взвешивание",
                    "note": "Вес 12,5 кг.",
                },
                {
                    "offset": 2,
                    "type": "Вакцинация",
                    "title": "Прививка от лептоспироза",
                    "time": time(12, 0),
                    "done": False,
                },
                {
                    "offset": 3,
                    "title": "Стрижка когтей",
                    "time": time(16, 0),
                    "done": False,
                },
            ],
            "food": [
                {
                    "days_ago": 180,
                    "name": "Acana Adult Small Breed",
                    "status": "Подошло",
                    "preference": "Понравилось",
                    "note": "Основной рацион.",
                },
                {
                    "days_ago": 60,
                    "name": "Говяжьи субпродукты",
                    "status": "Не подошло",
                    "preference": "Понравилось",
                    "reaction": "Зуд и покраснение кожи",
                    "note": "Исключить говядину из рациона.",
                },
                {
                    "days_ago": 12,
                    "name": "Лосось с рисом",
                    "status": "Наблюдать",
                    "preference": "Не понравилось",
                    "note": "Ест неохотно.",
                },
            ],
        },
    )

    # Виртуальный питомец — часть демо: его видно на каждой странице.
    if not Tamagochi.objects.filter(owner=user).exists():
        Tamagochi.objects.create(owner=user, name=_("Мурзик"), type="cat")

    return {
        "pets": Pet.objects.filter(owner=user).count(),
        "weights": WeightEntry.objects.filter(pet__owner=user).count(),
        "history": History.objects.filter(pet__owner=user).count(),
        "food": Food.objects.filter(pet__owner=user).count(),
    }
