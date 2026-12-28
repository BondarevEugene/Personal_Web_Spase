"""Versioned, original Academy training material. No customer data or external calls."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

LANGUAGES = ("uk", "en", "ru")
TRACKS = ("management", "business", "systems", "architecture", "product", "delivery")
# Stable identifiers link localized content, exercises, download bundles and lessons.
CURRICULUM = {
    "charter": ("management", 25, ("pmi", "iiba")),
    "stakeholders": ("management", 30, ("pmi", "iiba")),
    "process": ("business", 35, ("iiba", "bpmn")),
    "brd": ("business", 30, ("iiba", "pmi")),
    "srs": ("systems", 35, ("iiba", "iso")),
    "api": ("systems", 35, ("openapi", "asvs")),
    "architecture": ("architecture", 40, ("c4", "asvs")),
    "data": ("architecture", 35, ("iso", "asvs")),
    "journey": ("product", 30, ("iiba", "wcag")),
    "backlog": ("product", 30, ("scrum", "pmi")),
    "uat": ("delivery", 35, ("iso", "iiba", "asvs")),
    "handover": ("delivery", 30, ("pmi", "iso", "asvs")),
}
SOURCES = {
    "pmi": ("PMI · PMBOK® Guide", "https://www.pmi.org/standards/pmbok"),
    "iiba": ("IIBA · Business Analysis Standard", "https://www.iiba.org/knowledgehub/the-business-analysis-standard/"),
    "bpmn": ("OMG · BPMN 2.0.2", "https://www.omg.org/spec/BPMN/2.0.2/"),
    "iso": ("ISO/IEC/IEEE 29148 · Requirements engineering", "https://www.iso.org/standard/72089.html"),
    "openapi": ("OpenAPI Initiative · OpenAPI Specification", "https://spec.openapis.org/oas/"),
    "c4": ("Simon Brown · C4 model", "https://c4model.com/"),
    "scrum": ("Ken Schwaber & Jeff Sutherland · Scrum Guide", "https://scrumguides.org/scrum-guide.html"),
    "asvs": ("OWASP · ASVS", "https://owasp.org/projects/asvs/"),
    "wcag": ("W3C · WCAG 2.2", "https://www.w3.org/TR/WCAG22/"),
}

# Short visual maps. These are pedagogical illustrations, not machine-executable models.
DIAGRAMS = {
    "ru": {
        "charter": ("Наблюдение", "G-01 · цель", "Граница", "Приёмка"),
        "stakeholders": ("Риск R-01", "Владелец", "Мера", "Проверка"),
        "process": ("Сообщение", "Параметры", "Подтверждение", "Карточка CRM", "Номер"),
        "brd": ("G-01", "BR-01", "REQ-01", "TC-01"),
        "srs": ("BR-02", "REQ-02", "Повтор ключа", "TC-02"),
        "api": ("Bot", "Orders API · HTTPS", "PostgreSQL", "order_id"),
        "architecture": ("Клиент", "Telegram", "Bot / API", "PostgreSQL"),
        "data": ("Customer · 1", "Order · N", "OrderEvent · N"),
        "journey": ("Размер", "Количество", "Сводка", "Подтвердить"),
        "backlog": ("US-01 + US-02", "US-03", "US-04", "Релиз"),
        "uat": ("BR-01", "REQ-01", "US-01", "TC-01", "Факт"),
        "handover": ("Версия", "UAT", "Пилот", "G-01 · измерение"),
    },
    "uk": {
        "charter": ("Спостереження", "G-01 · мета", "Межі", "Приймання"),
        "stakeholders": ("Ризик R-01", "Власник", "Захід", "Перевірка"),
        "process": ("Повідомлення", "Параметри", "Підтвердження", "Картка CRM", "Номер"),
        "brd": ("G-01", "BR-01", "REQ-01", "TC-01"),
        "srs": ("BR-02", "REQ-02", "Повтор ключа", "TC-02"),
        "api": ("Bot", "Orders API · HTTPS", "PostgreSQL", "order_id"),
        "architecture": ("Клієнт", "Telegram", "Bot / API", "PostgreSQL"),
        "data": ("Customer · 1", "Order · N", "OrderEvent · N"),
        "journey": ("Розмір", "Кількість", "Зведення", "Підтвердити"),
        "backlog": ("US-01 + US-02", "US-03", "US-04", "Реліз"),
        "uat": ("BR-01", "REQ-01", "US-01", "TC-01", "Факт"),
        "handover": ("Версія", "UAT", "Пілот", "G-01 · вимірювання"),
    },
    "en": {
        "charter": ("Observation", "G-01 · goal", "Scope", "Acceptance"),
        "stakeholders": ("Risk R-01", "Owner", "Response", "Verification"),
        "process": ("Message", "Details", "Confirmation", "CRM record", "Order number"),
        "brd": ("G-01", "BR-01", "REQ-01", "TC-01"),
        "srs": ("BR-02", "REQ-02", "Retry key", "TC-02"),
        "api": ("Bot", "Orders API · HTTPS", "PostgreSQL", "order_id"),
        "architecture": ("Customer", "Telegram", "Bot / API", "PostgreSQL"),
        "data": ("Customer · 1", "Order · N", "OrderEvent · N"),
        "journey": ("Size", "Quantity", "Summary", "Confirm"),
        "backlog": ("US-01 + US-02", "US-03", "US-04", "Release"),
        "uat": ("BR-01", "REQ-01", "US-01", "TC-01", "Evidence"),
        "handover": ("Version", "UAT", "Pilot", "G-01 · measure"),
    },
}

TRACK_LABELS = {
    "ru": ("Управление проектами", "Бизнес-анализ", "Системный анализ", "Архитектура и данные",
           "Продукт и UX", "Проверка и эксплуатация"),
    "uk": ("Управління проєктами", "Бізнес-аналіз", "Системний аналіз", "Архітектура і дані",
           "Продукт і UX", "Перевірка й експлуатація"),
    "en": ("Project management", "Business analysis", "Systems analysis", "Architecture and data",
           "Product and UX", "Quality and operations"),
}


@dataclass(frozen=True)
class Field:
    label: str
    hint: str
    example: str


@dataclass(frozen=True)
class Lesson:
    slug: str
    number: int
    track: str
    minutes: int
    title: str
    summary: str
    theory: tuple[str, ...]
    exercise: str
    checks: tuple[str, ...]
    fields: tuple[Field, ...]
    sources: tuple[tuple[str, str], ...]
    diagram: tuple[str, ...]


def language(value: str) -> str:
    return value if value in LANGUAGES else "ru"


@lru_cache(maxsize=3)
def catalog(lang: str) -> tuple[Lesson, ...]:
    """Read the complete curated locale. Reject malformed or missing material."""
    lang = language(lang)
    source = Path(__file__).with_name("academy") / f"{lang}.txt"
    blocks = source.read_text(encoding="utf-8").strip().split("\n@")
    lessons = []
    for number, block in enumerate(blocks, 1):
        slug, title, summary, theory, exercise, checks, *entries = block.lstrip("@").splitlines()
        track, minutes, sources = CURRICULUM[slug]
        rows = tuple(Field(*entry.split("|")) for entry in entries)
        if len(rows) < 4 or len(checks.split("~")) < 3 or not all(
            part.strip() for row in rows for part in (row.label, row.hint, row.example)
        ):
            raise ValueError(f"Invalid Academy lesson {lang}/{slug}")
        lessons.append(Lesson(slug, number, track, minutes, title, summary, tuple(theory.split("~")),
                              exercise, tuple(checks.split("~")), rows, tuple(SOURCES[s] for s in sources),
                              DIAGRAMS[lang][slug]))
    if tuple(item.slug for item in lessons) != tuple(CURRICULUM):
        raise ValueError(f"Incomplete, duplicate or out-of-order Academy locale: {lang}")
    return tuple(lessons)


def labels(lang: str) -> dict[str, str]:
    return dict(zip(TRACKS, TRACK_LABELS[language(lang)], strict=True))


def find(lang: str, query: str, track: str) -> tuple[Lesson, ...]:
    track_labels = labels(lang)
    terms = query.casefold().split()
    matches = []
    for lesson in catalog(language(lang)):
        if track and lesson.track != track:
            continue
        haystack = " ".join(
            (lesson.title, lesson.summary, lesson.slug, track_labels[lesson.track], *lesson.theory,
             *(field.label for field in lesson.fields), *(field.example for field in lesson.fields))
        ).casefold()
        if all(term in haystack for term in terms):
            matches.append(lesson)
    return tuple(matches)
