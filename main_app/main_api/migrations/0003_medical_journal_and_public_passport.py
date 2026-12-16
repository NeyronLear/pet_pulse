import uuid

from django.db import migrations, models


def fill_public_tokens(apps, schema_editor):
    Pet = apps.get_model("main_api", "Pet")
    for pet in Pet.objects.filter(public_token__isnull=True):
        pet.public_token = uuid.uuid4()
        pet.save(update_fields=["public_token"])


class Migration(migrations.Migration):
    dependencies = [
        ("main_api", "0002_user_language"),
    ]

    operations = [
        migrations.AddField(
            model_name="pet",
            name="public_token",
            field=models.UUIDField(
                blank=True,
                editable=False,
                null=True,
                verbose_name="Токен публичного паспорта",
            ),
        ),
        migrations.AddField(
            model_name="history",
            name="clinic",
            field=models.CharField(
                blank=True, max_length=200, verbose_name="Клиника"
            ),
        ),
        migrations.AddField(
            model_name="history",
            name="doctor",
            field=models.CharField(
                blank=True, max_length=150, verbose_name="Врач"
            ),
        ),
        migrations.AddField(
            model_name="history",
            name="dosage",
            field=models.CharField(
                blank=True, max_length=200, verbose_name="Дозировка / схема"
            ),
        ),
        migrations.AlterField(
            model_name="history",
            name="note",
            field=models.TextField(
                blank=True, verbose_name="Повод обращения и наблюдения"
            ),
        ),
        migrations.AlterField(
            model_name="history",
            name="vet_conclusion",
            field=models.TextField(
                blank=True, verbose_name="Что сделано и заключение"
            ),
        ),
        migrations.RunPython(fill_public_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="pet",
            name="public_token",
            field=models.UUIDField(
                default=uuid.uuid4,
                editable=False,
                unique=True,
                verbose_name="Токен публичного паспорта",
            ),
        ),
    ]
