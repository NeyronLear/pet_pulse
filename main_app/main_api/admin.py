"""Настройки админки для приложения"""

from django.contrib import admin

from .models import (
    Food,
    History,
    MedCard,
    Pet,
    PushSubscription,
    ReminderDispatch,
    Tamagochi,
    User,
)


class AdminUser(admin.ModelAdmin):
    """Модель User для админки"""

    list_display = [
        "username",
        "email",
        "phone",
        "date_joined",
    ]
    search_fields = [
        "username",
        "email",
        "phone",
    ]
    list_filter = [
        "phone",
    ]

    class Meta:
        model = User


class AdminPet(admin.ModelAdmin):
    """Модель Pet для админки"""

    list_display = [
        "owner",
        "name",
        "species",
        "breed",
        "birth_date",
        "public_token",
        "created_at",
        "updated_at",
    ]
    search_fields = ["owner", "name", "species", "breed"]
    list_filter = [
        "owner",
        "species",
        "breed",
        "birth_date",
        "created_at",
        "updated_at",
    ]
    readonly_fields = ["public_token"]

    class Meta:
        model = Pet


class AdminMedcard(admin.ModelAdmin):
    """Модель Medcard для админки"""

    list_display = [
        "pet",
        "weight",
        "allergies",
        "chronic_conditions",
        "notes",
        "updated_at",
    ]
    search_fields = ["pet", "allergies", "chronic_conditions"]
    list_filter = ["pet", "allergies", "chronic_conditions", "updated_at"]

    class Meta:
        model = MedCard


class AdminFood(admin.ModelAdmin):
    """Модель Food для админки"""

    list_display = [
        "pet",
        "name",
        "date",
        "preference",
        "status",
        "reaction",
        "note",
        "created_at",
    ]
    search_fields = ["pet", "name", "preference", "status", "reaction"]
    list_filter = ["pet", "preference", "status", "date"]

    class Meta:
        model = Food


class AdminHistory(admin.ModelAdmin):
    """Модель History для админки"""

    list_display = [
        "pet",
        "type",
        "title",
        "date",
        "time",
        "clinic",
        "doctor",
        "dosage",
        "note",
        "vet_conclusion",
        "next_date",
        "done",
        "created_at",
    ]
    search_fields = ["pet", "type", "title", "clinic", "doctor", "note", "created_at"]
    list_filter = ["pet", "type", "created_at", "date", "next_date", "done"]

    class Meta:
        model = History


class AdminPushSubscription(admin.ModelAdmin):
    """Модель PushSubscription для админки"""

    list_display = ["user", "endpoint", "created_at"]
    search_fields = ["user__username", "endpoint"]
    list_filter = ["created_at"]

    class Meta:
        model = PushSubscription


class AdminTamagochi(admin.ModelAdmin):
    """Модель Tamagochi для админки"""

    list_display = ["owner", "name", "type", "created_at", "updated_at"]
    search_fields = ["owner__username", "name"]
    list_filter = ["type", "created_at"]

    class Meta:
        model = Tamagochi


class AdminReminderDispatch(admin.ModelAdmin):
    """Отметки об отправленных push-сводках для админки"""

    list_display = ["user", "date", "slot", "sent_at"]
    search_fields = ["user__username"]
    list_filter = ["slot", "date", "sent_at"]

    class Meta:
        model = ReminderDispatch


admin.site.register(Tamagochi, AdminTamagochi)
admin.site.register(ReminderDispatch, AdminReminderDispatch)
admin.site.register(User, AdminUser)
admin.site.register(Pet, AdminPet)
admin.site.register(MedCard, AdminMedcard)
admin.site.register(Food, AdminFood)
admin.site.register(History, AdminHistory)
admin.site.register(PushSubscription, AdminPushSubscription)

admin.site.site_url = "http://127.0.0.1:8000/user"
