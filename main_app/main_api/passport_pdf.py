"""PDF-версия публичного медпаспорта питомца.

Содержимое то же, что на HTML-странице: только безопасные публичные данные
(без заметок медкарты, почты владельца и скрытых напоминаний). Кириллица
рисуется вендоренными шрифтами Liberation Sans: встроенный в ReportLab
Vera.ttf кириллицу не содержит, а в образе python:3.12-slim шрифтов нет.
"""

import io
import re
from pathlib import Path
from xml.sax.saxutils import escape

import segno
from django.utils.translation import gettext as _
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Flowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

FONT_REGULAR = "PassportSans"
FONT_BOLD = "PassportSans-Bold"
FONT_DIR = Path(__file__).resolve().parent / "fonts"

GREEN = colors.HexColor("#258a67")
DEEP = colors.HexColor("#235846")
INK = colors.HexColor("#26332f")
MUTED = colors.HexColor("#687570")
LINE = colors.HexColor("#dfe9e4")
PAPER = colors.HexColor("#f5faf7")
MINT = colors.HexColor("#e5f4ed")

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 42
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN

# Управляющие символы, недопустимые в разметке ReportLab Paragraph.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _register_fonts() -> None:
    """Регистрирует шрифты один раз при импорте модуля."""
    if FONT_REGULAR in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(
        TTFont(FONT_REGULAR, str(FONT_DIR / "LiberationSans-Regular.ttf"))
    )
    pdfmetrics.registerFont(
        TTFont(FONT_BOLD, str(FONT_DIR / "LiberationSans-Bold.ttf"))
    )
    pdfmetrics.registerFontFamily(
        FONT_REGULAR,
        normal=FONT_REGULAR,
        bold=FONT_BOLD,
        italic=FONT_REGULAR,
        boldItalic=FONT_BOLD,
    )


_register_fonts()


def _text(value) -> str:
    """Безопасный текст для Paragraph: экранирует разметку и сохраняет переносы."""
    raw = "" if value is None else str(value)
    raw = _CONTROL_CHARS.sub("", raw.replace("\r\n", "\n").replace("\r", "\n"))
    return escape(raw).replace("\n", "<br/>")


def _styles() -> dict:
    base = ParagraphStyle(
        "passport-body",
        fontName=FONT_REGULAR,
        fontSize=9.5,
        leading=13,
        textColor=INK,
    )
    return {
        "brand": ParagraphStyle(
            "passport-brand",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=21,
            leading=24,
            textColor=DEEP,
            spaceAfter=8,
        ),
        "eyebrow": ParagraphStyle(
            "passport-eyebrow",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=7.5,
            leading=10,
            textColor=GREEN,
            spaceAfter=2,
        ),
        "title": ParagraphStyle(
            "passport-title",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=22,
            leading=26,
            spaceAfter=3,
        ),
        "meta": ParagraphStyle(
            "passport-meta",
            parent=base,
            fontSize=9.5,
            leading=13,
            textColor=MUTED,
        ),
        "hint": ParagraphStyle(
            "passport-hint",
            parent=base,
            fontSize=9,
            leading=12,
            textColor=DEEP,
        ),
        "h2": ParagraphStyle(
            "passport-h2",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=12,
            leading=15,
            textColor=GREEN,
            spaceBefore=12,
            spaceAfter=5,
        ),
        "entry_title": ParagraphStyle(
            "passport-entry-title",
            parent=base,
            leading=13,
            spaceBefore=3,
        ),
        "body": base,
        "muted": ParagraphStyle(
            "passport-muted",
            parent=base,
            fontSize=8.5,
            leading=12,
            textColor=MUTED,
        ),
        "record_next": ParagraphStyle(
            "passport-record-next",
            parent=base,
            fontSize=9,
            leading=12,
            textColor=DEEP,
        ),
        "fact_label": ParagraphStyle(
            "passport-fact-label",
            parent=base,
            fontSize=7,
            leading=9,
            textColor=MUTED,
            spaceAfter=2,
        ),
        "fact_value": ParagraphStyle(
            "passport-fact-value",
            parent=base,
            fontSize=9,
            leading=12,
        ),
    }


class QrFlowable(Flowable):
    """Векторный QR-код из матрицы segno: не зависит от шрифтов и не мылится."""

    def __init__(self, url: str, size: float = 104):
        super().__init__()
        self.matrix = segno.make(url, error="m").matrix
        self.size = size

    def wrap(self, available_width, available_height):
        return self.size, self.size

    def draw(self):
        canvas = self.canv
        size = self.size
        canvas.setFillColor(colors.white)
        canvas.rect(0, 0, size, size, fill=1, stroke=0)

        modules = len(self.matrix)
        quiet = 2
        cell = size / (modules + 2 * quiet)
        canvas.setFillColor(DEEP)
        path = canvas.beginPath()
        for y, row in enumerate(self.matrix):
            for x, dark in enumerate(row):
                if dark:
                    px = (x + quiet) * cell
                    py = size - (y + quiet + 1) * cell
                    path.rect(px, py, cell, cell)
        canvas.drawPath(path, fill=1, stroke=0)

        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.rect(0, 0, size, size, fill=0, stroke=1)


def _header(pet, species_label: str, public_url: str, styles: dict):
    meta_parts = [species_label] if species_label else []
    if pet.breed:
        meta_parts.append(pet.breed)
    left = [
        Paragraph("PetPulse", styles["brand"]),
        Paragraph(_text(_("МЕДИЦИНСКИЙ ПАСПОРТ")), styles["eyebrow"]),
        Paragraph(_text(pet.name), styles["title"]),
    ]
    if meta_parts:
        left.append(Paragraph(_text(" · ".join(meta_parts)), styles["meta"]))
    if pet.birth_date:
        left.append(
            Paragraph(
                f"{_text(_('Дата рождения:'))} {pet.birth_date:%d.%m.%Y}",
                styles["meta"],
            )
        )

    table = Table(
        [[left, QrFlowable(public_url, size=104)]],
        colWidths=[CONTENT_WIDTH - 118, 118],
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return table


def _hint(text: str, styles: dict):
    table = Table([[Paragraph(_text(text), styles["hint"])]], colWidths=[CONTENT_WIDTH])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), MINT),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return table


def _facts(medcard, styles: dict):
    not_specified = _("не указаны")
    allergies = (medcard.allergies if medcard else "") or not_specified
    chronic = (medcard.chronic_conditions if medcard else "") or not_specified
    if medcard and medcard.weight is not None:
        weight = f"{medcard.weight} {_('кг')}"
    else:
        weight = _("не указан")

    cells = []
    col_width = CONTENT_WIDTH / 3
    for label, value in (
        (_("Аллергии"), allergies),
        (_("Хронические заболевания"), chronic),
        (_("Вес"), weight),
    ):
        inner = Table(
            [
                [Paragraph(_text(label), styles["fact_label"])],
                [Paragraph(_text(value), styles["fact_value"])],
            ],
            colWidths=[col_width - 8],
        )
        inner.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), PAPER),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (0, 0), 8),
                    ("BOTTOMPADDING", (0, 0), (0, 0), 1),
                    ("TOPPADDING", (0, 1), (0, 1), 1),
                    ("BOTTOMPADDING", (0, 1), (0, 1), 8),
                ]
            )
        )
        cells.append(inner)

    table = Table([cells], colWidths=[col_width] * 3)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ("LEFTPADDING", (1, 0), (1, 0), 6),
                ("RIGHTPADDING", (0, 0), (0, 0), 6),
                ("LEFTPADDING", (2, 0), (2, 0), 6),
                ("RIGHTPADDING", (1, 0), (1, 0), 6),
            ]
        )
    )
    return table


def _date(value) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def _entry_title(title: str, date_value, time_value, styles: dict):
    when = _date(date_value)
    if time_value:
        when = f"{when} · {time_value:%H:%M}"
    return Paragraph(
        f"<b>{_text(title)}</b>  <font color='#687570'>{_text(when)}</font>",
        styles["entry_title"],
    )


def _visit_parts(visit, styles: dict):
    parts = [_entry_title(visit.title, visit.date, visit.time, styles)]
    where = " · ".join(part for part in (visit.clinic, visit.doctor) if part)
    if where:
        parts.append(Paragraph(_text(where), styles["muted"]))
    if visit.note:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Почему обращались:'))}</b> {_text(visit.note)}",
                styles["body"],
            )
        )
    if visit.vet_conclusion:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Что сделали:'))}</b> {_text(visit.vet_conclusion)}",
                styles["body"],
            )
        )
    if visit.next_date:
        parts.append(
            Paragraph(
                f"{_text(_('Следующий визит:'))} {_date(visit.next_date)}",
                styles["record_next"],
            )
        )
    return parts


def _medication_parts(medication, styles: dict):
    parts = [_entry_title(medication.title, medication.date, None, styles)]
    if medication.dosage:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Дозировка / схема:'))}</b> {_text(medication.dosage)}",
                styles["body"],
            )
        )
    if medication.note:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Зачем назначен:'))}</b> {_text(medication.note)}",
                styles["body"],
            )
        )
    if medication.vet_conclusion:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Результат:'))}</b> {_text(medication.vet_conclusion)}",
                styles["body"],
            )
        )
    if medication.next_date:
        parts.append(
            Paragraph(
                f"{_text(_('Курс до:'))} {_date(medication.next_date)}",
                styles["record_next"],
            )
        )
    return parts


def _prevention_parts(record, styles: dict):
    parts = [_entry_title(record.title, record.date, None, styles)]
    if record.note:
        parts.append(Paragraph(_text(record.note), styles["body"]))
    if record.vet_conclusion:
        parts.append(
            Paragraph(
                f"<b>{_text(_('Что сделали:'))}</b> {_text(record.vet_conclusion)}",
                styles["body"],
            )
        )
    if record.next_date:
        parts.append(
            Paragraph(
                f"{_text(_('Следующая дата:'))} {_date(record.next_date)}",
                styles["record_next"],
            )
        )
    return parts


def _section(story, title, records, render_parts, empty_text, styles):
    story.append(
        Paragraph(
            f"{_text(title)} <font color='#687570' size='9'>{len(records)}</font>",
            styles["h2"],
        )
    )
    if not records:
        story.append(Paragraph(_text(empty_text), styles["muted"]))
        return
    for record in records:
        story.extend(render_parts(record, styles))
        story.append(Spacer(1, 6))


def build_passport_pdf(
    *,
    pet,
    owner_name: str,
    medcard,
    visits,
    medications,
    prevention,
    public_url: str,
    species_label: str,
) -> bytes:
    """Собирает PDF публичного паспорта и возвращает байты файла."""
    buffer = io.BytesIO()
    styles = _styles()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN + 8,
        title=f"{pet.name} · {_('Паспорт питомца')}",
        author="PetPulse",
        pageCompression=0,
    )

    story = [
        _header(pet, species_label, public_url, styles),
        Spacer(1, 10),
        _hint(
            _("Если вы нашли питомца, свяжитесь с владельцем по контактам ниже."),
            styles,
        ),
        Paragraph(_text(_("Контакт владельца")), styles["h2"]),
    ]
    if owner_name:
        story.append(Paragraph(f"<b>{_text(owner_name)}</b>", styles["body"]))
    if pet.owner.phone:
        story.append(Paragraph(_text(pet.owner.phone), styles["body"]))
    else:
        story.append(Paragraph(_text(_("Телефон не указан.")), styles["muted"]))

    story.append(Paragraph(_text(_("Важное о здоровье")), styles["h2"]))
    story.append(_facts(medcard, styles))

    _section(
        story,
        _("Визиты в клинику"),
        visits,
        _visit_parts,
        _("Пока нет записей о визитах."),
        styles,
    )
    _section(
        story,
        _("Препараты"),
        medications,
        _medication_parts,
        _("Пока нет записей о препаратах."),
        styles,
    )
    _section(
        story,
        _("Вакцинации и обработки"),
        prevention,
        _prevention_parts,
        _("Пока нет записей о вакцинациях и обработках."),
        styles,
    )

    footer_text = f"PetPulse · {_('С заботой о тех, кто рядом')} · {public_url}"

    def draw_footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(MARGIN, MARGIN - 10, PAGE_WIDTH - MARGIN, MARGIN - 10)
        canvas.setFont(FONT_REGULAR, 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(MARGIN, 24, footer_text)
        canvas.drawRightString(PAGE_WIDTH - MARGIN, 24, str(doc.page))
        canvas.restoreState()

    document.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buffer.getvalue()
