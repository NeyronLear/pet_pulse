"""Рассылка push-напоминаний о запланированных делах питомцев.
Запускается раз в день по расписанию (cron на сервере)."""

from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from main_api.models import History
from main_api.push import push_enabled, send_push

REMINDERS_URL = "/user/#reminders"


def collect_reminders(today) -> dict:
    """Пользователь → строки уведомления на его языке (User.language).
    Напоминание — запись History с done=False: о ней пишем в день события и накануне.
    У выполненных записей бывает next_date (повторная прививка и т. п.) — о ней пишем накануне.
    """
    tomorrow = today + timedelta(days=1)
    records = (
        History.objects.filter(
            Q(done=False, date__in=[today, tomorrow]) | Q(next_date=tomorrow)
        )
        .select_related("pet__owner")
        .order_by("date", "time", "id")
    )

    lines = defaultdict(list)
    for record in records:
        # cron не знает язык браузера, поэтому берём сохранённый язык владельца
        with translation.override(record.pet.owner.language):
            if not record.done and record.date in (today, tomorrow):
                when = _("Сегодня") if record.date == today else _("Завтра")
                context = {
                    "when": when,
                    "title": record.title,
                    "pet": record.pet.name,
                }
                if record.time:
                    context["time"] = f"{record.time:%H:%M}"
                    line = _("%(when)s в %(time)s: %(title)s (%(pet)s)") % context
                else:
                    line = _("%(when)s: %(title)s (%(pet)s)") % context
                lines[record.pet.owner].append(line)
            if record.next_date == tomorrow:
                lines[record.pet.owner].append(
                    _("Завтра повторить: %(title)s (%(pet)s)")
                    % {"title": record.title, "pet": record.pet.name}
                )
    return lines


class Command(BaseCommand):
    help = _("Отправляет push-напоминания о делах на сегодня и завтра")

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help=_("Только показать, что было бы отправлено"),
        )

    def handle(self, *args, **options):
        if not push_enabled() and not options["dry_run"]:
            self.stderr.write(_("VAPID-ключи не заданы, push выключен."))
            return

        reminders = collect_reminders(timezone.localdate())
        sent = 0
        for user, lines in reminders.items():
            # заголовок и тело собираем на языке получателя
            with translation.override(user.language):
                title = (
                    _("PetPulse: напоминание")
                    if len(lines) == 1
                    else _("PetPulse: дел — %(count)s") % {"count": len(lines)}
                )
                body = "\n".join(lines)
            if options["dry_run"]:
                self.stdout.write(f"{user}: {title}\n{body}\n")
                continue
            sent += send_push(user, title, body, REMINDERS_URL)
        self.stdout.write(
            _("Пользователей с напоминаниями: %(count)s, отправлено push: %(sent)s")
            % {"count": len(reminders), "sent": sent}
        )
