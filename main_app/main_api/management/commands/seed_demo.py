"""Заполняет аккаунты демонстрационными данными для показа на защите.

Без параметров обрабатывает аккаунты жюри (judge-*), которые ещё пустые.
Конкретный аккаунт можно указать через --user, а уже заполненный — пересоздать
через --reset. Повторный запуск не дублирует записи.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from main_api.demo import seed_demo


class Command(BaseCommand):
    help = _("Заполняет аккаунты жюри демо-питомцами, историей, весом и питанием")

    def add_arguments(self, parser):
        parser.add_argument(
            "--user",
            help=_("Логин аккаунта, который нужно заполнить (по умолчанию — все judge-*)"),
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help=_("Удалить питомцев аккаунта и заполнить заново"),
        )

    def handle(self, *args, **options):
        User = get_user_model()
        if options["user"]:
            users = list(User.objects.filter(username=options["user"]))
            if not users:
                raise CommandError(_("Аккаунт %(username)s не найден.") % {"username": options["user"]})
        else:
            users = list(
                User.objects.filter(username__startswith="judge-").order_by("id")
            )
            if not users:
                self.stdout.write(
                    _("Аккаунтов жюри пока нет. Укажите --user или войдите через «Вход для жюри».")
                )
                return

        for user in users:
            if options["reset"]:
                user.pets.all().delete()
            result = seed_demo(user)
            if result is None:
                self.stdout.write(
                    _("%(username)s: данные уже есть — пропуск (--reset, чтобы заменить).")
                    % {"username": user.username}
                )
                continue
            self.stdout.write(
                _(
                    "%(username)s: питомцев — %(pets)s, замеров веса — %(weights)s, "
                    "записей здоровья — %(history)s, записей о питании — %(food)s"
                )
                % {"username": user.username, **result}
            )
