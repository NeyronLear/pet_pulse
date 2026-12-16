"""Рассылка push-напоминаний о запланированных делах питомцев.

Запускается каждый час по расписанию (cron на сервере). Пользователь получает
сводку в свои локальные 08:00 (дела на сегодня) и 20:00 (дела и повторные
процедуры на завтра) по часовому поясу User.timezone. Отметка ReminderDispatch
не даёт отправить один и тот же слот дважды, даже если cron запустили повторно.
"""

from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from main_api.models import History, ReminderDispatch, User
from main_api.push import push_enabled, send_push

REMINDERS_URL = "/user/#reminders"
MORNING_HOUR = 8
EVENING_HOUR = 20
SLOTS = ("morning", "evening")


def _user_zone(name: str | None) -> ZoneInfo:
    """IANA-зона пользователя; пустое или неизвестное значение — UTC."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo("UTC")


def _task_line(record: History, when: str) -> str:
    """Строка о невыполненном деле с временем или без него (язык уже активен)."""
    context = {"when": when, "title": record.title, "pet": record.pet.name}
    if record.time:
        context["time"] = f"{record.time:%H:%M}"
        return _("%(when)s в %(time)s: %(title)s (%(pet)s)") % context
    return _("%(when)s: %(title)s (%(pet)s)") % context


def collect_reminders(today, slot: str = "morning") -> dict:
    """Пользователь → строки уведомления на его языке (User.language).

    morning — дела на сегодня: невыполненные записи с датой today.
    evening — дела на завтра (date=tomorrow) и повторные процедуры (next_date=tomorrow),
    чтобы напомнить вечером накануне.
    """
    if slot not in SLOTS:
        raise ValueError(f"unknown slot: {slot}")
    tomorrow = today + timedelta(days=1)
    if slot == "morning":
        records = History.objects.filter(done=False, date=today)
    else:
        records = History.objects.filter(
            Q(done=False, date=tomorrow) | Q(next_date=tomorrow)
        )
    records = records.select_related("pet__owner").order_by("date", "time", "id")

    lines = defaultdict(list)
    for record in records:
        # cron не знает язык браузера, поэтому берём сохранённый язык владельца
        with translation.override(record.pet.owner.language):
            owner = record.pet.owner
            if slot == "morning":
                lines[owner].append(_task_line(record, _("Сегодня")))
                continue
            if not record.done and record.date == tomorrow:
                lines[owner].append(_task_line(record, _("Завтра")))
            if record.next_date == tomorrow:
                lines[owner].append(
                    _("Завтра повторить: %(title)s (%(pet)s)")
                    % {"title": record.title, "pet": record.pet.name}
                )
    return lines


class Command(BaseCommand):
    help = _("Отправляет push-напоминания в локальные 08:00 и 20:00")

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help=_("Только показать, что было бы отправлено"),
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        if not push_enabled() and not dry_run:
            self.stderr.write(_("VAPID-ключи не заданы, push выключен."))
            return

        now = timezone.now()
        # Группируем по локальной дате и слоту: у пользователей из разных зон
        # дата может отличаться, а collect_reminders строит сводку на одну дату.
        grouped = defaultdict(list)
        for user in User.objects.all().order_by("id"):
            local_now = now.astimezone(_user_zone(user.timezone))
            if local_now.hour == MORNING_HOUR:
                slot = "morning"
            elif local_now.hour == EVENING_HOUR:
                slot = "evening"
            else:
                continue
            grouped[(local_now.date(), slot)].append(user)

        sent = 0
        count = 0
        for (local_date, slot), users in grouped.items():
            reminders = collect_reminders(local_date, slot)
            for user in users:
                lines = reminders.get(user)
                if not lines:
                    continue
                if dry_run:
                    if ReminderDispatch.objects.filter(
                        user=user, date=local_date, slot=slot
                    ).exists():
                        continue
                    with translation.override(user.language):
                        title = (
                            _("PetPulse: напоминание")
                            if len(lines) == 1
                            else _("PetPulse: дел — %(count)s")
                            % {"count": len(lines)}
                        )
                        body = "\n".join(lines)
                    self.stdout.write(f"{user}: {title}\n{body}\n")
                    count += 1
                    continue

                dispatch, created = ReminderDispatch.objects.get_or_create(
                    user=user, date=local_date, slot=slot
                )
                if not created:
                    continue
                with translation.override(user.language):
                    title = (
                        _("PetPulse: напоминание")
                        if len(lines) == 1
                        else _("PetPulse: дел — %(count)s")
                        % {"count": len(lines)}
                    )
                    body = "\n".join(lines)
                count += 1
                sent += send_push(user, title, body, REMINDERS_URL)
        self.stdout.write(
            _("Пользователей с напоминаниями: %(count)s, отправлено push: %(sent)s")
            % {"count": count, "sent": sent}
        )
