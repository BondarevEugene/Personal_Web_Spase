"""Typed editorial entries in the existing draft/published snapshot table.

Original source articles keep their legacy section-list format. New material
stores a versioned object in each snapshot; no schema or data migration.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from omni_site import editorial_media as images
from omni_site import editorial_storage as storage
from omni_site.editorial import ARTICLE_BY_SLUG, Article, Section
from portal.models import PublicArticleRevision, utcnow

KINDS = {"news": "Новости", "article": "Статьи", "guide": "Полезные материалы"}
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_RESERVED = {"new", "entries", "search-console"}
_KEYS = {"version", "kind", "topic", "keywords", "seo_title", "seo_description", "archived", "sections", "media"}


def valid_slug(slug: str) -> bool:
    return (
        3 <= len(slug) <= 80
        and bool(_SLUG.fullmatch(slug))
        and slug not in ARTICLE_BY_SLUG
        and slug not in _RESERVED
    )


def _short(value, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError("Недопустимые метаданные материала")
    return value.strip()


def decode(data: str) -> dict:
    from omni_site.content_store import parse_sections

    value = json.loads(data)
    if isinstance(value, dict) and set(value) == _KEYS - {"media"}:
        value["media"] = {}
    if (
        not isinstance(value, dict) or set(value) != _KEYS
        or type(value["version"]) is not int or value["version"] != 1
        or not isinstance(value["kind"], str) or value["kind"] not in KINDS
        or type(value["archived"]) is not bool
    ):
        raise ValueError("Недопустимый формат материала")
    for key, limit in (("topic", 80), ("keywords", 180), ("seo_title", 60), ("seo_description", 160)):
        value[key] = _short(value[key], limit)
    value["sections"] = parse_sections(json.dumps(value["sections"], ensure_ascii=False))
    value["media"] = images.validate_media(value["media"])
    if any(int(slot) > len(value["sections"]) for slot in value["media"]):
        raise ValueError("Иллюстрация не связана с разделом")
    return value


def encode(
    kind: str, topic: str, keywords: str, seo_title: str, seo_description: str,
    sections: tuple[Section, ...], *, archived: bool = False, media: dict | None = None,
) -> str:
    data = json.dumps({
        "version": 1, "kind": kind, "topic": topic.strip(),
        "keywords": keywords.strip(), "seo_title": seo_title.strip(),
        "seo_description": seo_description.strip(), "archived": archived, "media": media or {},
        "sections": [{"heading": item.heading, "body": item.body} for item in sections],
    }, ensure_ascii=False)
    decode(data)
    return data


def _with_archive(data: str, archived: bool) -> str:
    value = decode(data)
    return encode(
        value["kind"], value["topic"], value["keywords"], value["seo_title"],
        value["seo_description"], value["sections"], archived=archived, media=value["media"],
    )


def _record(db, slug: str, lock: bool = False):
    if not valid_slug(slug):
        return None
    query = select(PublicArticleRevision).where(PublicArticleRevision.slug == slug)
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


def read_record(db, slug: str):
    return _record(db, slug)


def _validated_copy(title: str, excerpt: str) -> tuple[str, str]:
    title, excerpt = title.strip(), excerpt.strip()
    if not 12 <= len(title) <= 180 or not 30 <= len(excerpt) <= 450:
        raise ValueError("Проверьте длину заголовка и краткого описания")
    return title, excerpt


def _touch(record, author: str):
    record.updated_by_id = author
    record.updated_at = utcnow()


def revision_token(record) -> str:
    return record.updated_at.isoformat(timespec="microseconds")


def _current(db, slug: str, revision: str):
    record = _record(db, slug, lock=True)
    if record is None:
        raise LookupError("Материал не найден")
    if not revision or revision != revision_token(record):
        raise RuntimeError("Редакция изменилась. Откройте её заново.")
    return record


def create(db, slug: str, title: str, excerpt: str, data: str, author: str):
    if not valid_slug(slug):
        raise ValueError("Slug: 3–80 символов, латиница, цифры и дефисы; адрес должен быть уникальным")
    title, excerpt = _validated_copy(title, excerpt)
    decode(data)
    if _record(db, slug) is not None:
        raise RuntimeError("Материал с таким адресом уже существует")
    record = PublicArticleRevision(slug=slug, draft_title=title, draft_excerpt=excerpt, draft_sections=data)
    _touch(record, author)
    db.add(record)
    db.flush()
    return record


def update(db, slug: str, revision: str, title: str, excerpt: str, data: str, author: str):
    title, excerpt = _validated_copy(title, excerpt)
    record = _current(db, slug, revision)
    old = decode(record.draft_sections)
    record.draft_title, record.draft_excerpt = title, excerpt
    new = decode(data)
    media = {slot: item for slot, item in old["media"].items() if int(slot) <= len(new["sections"])}
    record.draft_sections = encode(
        new["kind"], new["topic"], new["keywords"], new["seo_title"], new["seo_description"],
        new["sections"], archived=old["archived"], media=media,
    )
    _touch(record, author)


def publish(db, slug: str, revision: str, author: str):
    record = _current(db, slug, revision)
    _validated_copy(record.draft_title, record.draft_excerpt)
    record.draft_sections = _with_archive(record.draft_sections, False)
    record.published_title = record.draft_title
    record.published_excerpt = record.draft_excerpt
    record.published_sections = record.draft_sections
    record.published_at = utcnow()
    _touch(record, author)


def archive(db, slug: str, revision: str, author: str):
    record = _current(db, slug, revision)
    # Retain both snapshots, including the last publication; the state alone hides it.
    record.draft_sections = _with_archive(record.draft_sections, True)
    _touch(record, author)


def change_media(db, slug: str, revision: str, slot: int, author: str, item: dict | None):
    record = _current(db, slug, revision)
    value = decode(record.draft_sections)
    if not 0 <= slot <= len(value["sections"]):
        raise ValueError("Такого раздела нет")
    media = value["media"]
    if item is not None:
        # Enforce the slot limit before creating any external object.
        if str(slot) not in media and len(media) >= images.MAX_IMAGES:
            raise ValueError("До трёх изображений на материал")
        item = storage.persist(slug, item)
    if item is None:
        media.pop(str(slot), None)
    else:
        media[str(slot)] = item
    record.draft_sections = encode(
        value["kind"], value["topic"], value["keywords"], value["seo_title"],
        value["seo_description"], value["sections"], archived=value["archived"], media=media,
    )
    _touch(record, author)


def legacy_media_count(record) -> int:
    snapshots = (record.draft_sections, record.published_sections)
    unique = {
        item["sha256"]
        for snapshot in snapshots if snapshot
        for item in decode(snapshot)["media"].values()
        if item.get("storage") != "r2"
    }
    return len(unique)


def migrate_media(db, slug: str, revision: str, author: str):
    """Explicitly migrate both copies, preserving publication content and timestamps."""
    record = _current(db, slug, revision)
    if not legacy_media_count(record):
        raise ValueError("Нет изображений для переноса")
    cache = {}

    def convert(snapshot):
        value = decode(snapshot)
        for slot, item in value["media"].items():
            if item.get("storage") != "r2":
                digest = item["sha256"]
                if digest not in cache:
                    cache[digest] = storage.persist(slug, item, require_r2=True)
                value["media"][slot] = {**cache[digest], "alt": item["alt"]}
        return encode(
            value["kind"], value["topic"], value["keywords"], value["seo_title"],
            value["seo_description"], value["sections"], archived=value["archived"], media=value["media"],
        )

    # No database state changes until every object is successfully uploaded and checked.
    draft = convert(record.draft_sections)
    published = convert(record.published_sections) if record.published_sections else None
    record.draft_sections, record.published_sections = draft, published
    _touch(record, author)


def read_media(db, slug: str, slot: int, digest: str, *, private: bool = False) -> bytes | None:
    try:
        record = _record(db, slug)
    except OperationalError:
        db.rollback()
        return None
    if record is None or (not private and article_for(record) is None):
        return None
    try:
        value = decode(record.draft_sections if private else record.published_sections)
        item = value["media"].get(str(slot))
        return storage.read(slug, item, digest) if item else None
    except (TypeError, ValueError):
        return None


def article_for(record) -> Article | None:
    if not record or not record.published_at or not (
        record.published_title and record.published_excerpt and record.published_sections
    ):
        return None
    try:
        if decode(record.draft_sections)["archived"]:
            return None
        content = decode(record.published_sections)
    except (TypeError, ValueError):
        # Unrecognised new formats are never rendered publicly.
        return None
    if content["archived"]:
        return None
    category = KINDS[content["kind"]] + (" · " + content["topic"] if content["topic"] else "")
    return Article(
        slug=record.slug, title=record.published_title, category=category,
        excerpt=record.published_excerpt, product="Обсудить проект", product_url="/studio#contact",
        source_url="", sections=content["sections"], keywords=content["keywords"],
        kind=content["kind"], custom=True, seo_title=content["seo_title"],
        seo_description=content["seo_description"], published_date=record.published_at.strftime("%d.%m.%Y"),
        media=images.public_links(record.slug, content["media"]),
    )


def published_entry(db, slug: str) -> Article | None:
    if not valid_slug(slug):
        return None
    try:
        return article_for(_record(db, slug))
    except OperationalError:
        db.rollback()
        return None


def _records(db):
    return db.scalars(
        select(PublicArticleRevision)
        .where(PublicArticleRevision.slug.not_in(tuple(ARTICLE_BY_SLUG)))
        .order_by(PublicArticleRevision.updated_at.desc(), PublicArticleRevision.slug)
    ).all()


def published_entries(db) -> tuple[Article, ...]:
    try:
        records = _records(db)
    except OperationalError:
        db.rollback()
        return ()
    records = sorted(
        (record for record in records if record.published_at),
        key=lambda record: record.published_at,
        reverse=True,
    )
    return tuple(item for record in records if (item := article_for(record)) is not None)


def list_entries(db) -> list[dict]:
    result = []
    for record in _records(db):
        try:
            content = decode(record.draft_sections)
        except (TypeError, ValueError):
            continue
        public = article_for(record)
        changed = (
            record.draft_title != record.published_title
            or record.draft_excerpt != record.published_excerpt
            or record.draft_sections != record.published_sections
        )
        status = (
            "Архив" if content["archived"] else
            "Опубликовано · новые правки" if public and changed else
            "Опубликовано" if public else "Черновик"
        )
        result.append({
            "slug": record.slug, "title": record.draft_title, "kind": KINDS[content["kind"]],
            "status": status, "public": public is not None, "updated_at": record.updated_at,
            "r2_count": sum(item.get("storage") == "r2" for item in content["media"].values()),
            "inline_count": sum(item.get("storage") != "r2" for item in content["media"].values()),
            "legacy_media_count": legacy_media_count(record),
        })
    return result
