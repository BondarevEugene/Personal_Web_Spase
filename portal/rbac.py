"""Explicit, deny-by-default permissions for delegated platform access.

Legacy allowlists remain additive. Delegated users never become legacy operators:
each request must match a known route, action and product. Owner-only checks in
the underlying endpoint remain in force.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import ForeignKey, String, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, session_factory

OPERATIONS = {"read": "Просмотр", "create": "Создание", "edit": "Изменение",
              "remove": "Отзыв / архив / сторно", "export": "Выгрузка"}
SCOPES = {"all": "Все продукты и общие разделы", "food_porn": "Food_Porn",
          "numerologicsbot": "Numerology", "web_factory": "OmniFactory / Web Factory", "gen-os": "GEN-OS"}


@dataclass(frozen=True)
class Profile:
    title: str
    description: str
    sections: frozenset[str]
    operations: frozenset[str]


def profile(title, description, sections, operations):
    return Profile(title, description, frozenset(sections.split()), frozenset(operations.split()))


PROFILES = {
    "director": profile("Операционный директор", "Все рабочие разделы, отчёты, финансы и мониторинг. Только чтение.",
                        "management sales support projects finance accounting marketing technical content",
                        "read"),
    "accountant": profile("Бухгалтер", "Учёт операций, сверки, налоги, закрытие периода и выгрузки.",
                          "finance accounting", "read create edit remove export"),
    "analyst": profile("Финансовый аналитик", "Анализ экономики и финансов без изменения учёта.",
                       "finance accounting", "read export"),
    "manager": profile("Руководитель", "KPI, проекты, задачи и сроки.", "management projects", "read create edit"),
    "sales": profile("Менеджер продаж", "Заявки, клиенты, этапы и передача проекта.",
                     "sales", "read create edit"),
    "marketer": profile("Маркетолог", "Кампании, ссылки и результаты продвижения.",
                        "marketing", "read create edit export"),
    "helpdesk": profile("Специалист поддержки", "Обращения, ответы и статусы.",
                        "support", "read create edit"),
    "engineer": profile("Технический специалист", "Паспорта, мониторинг и документация своих продуктов.",
                        "technical", "read"),
    "editor": profile("Контент-менеджер", "Редакция сайта, материалы и публикации.",
                      "content", "read create edit remove"),
    "auditor": profile("Аудитор", "Сводные и детальные отчёты, реестр, контроль без изменений.",
                       "management finance accounting technical", "read export"),
}


class DelegatedGrant(Base):
    __tablename__ = "portal_delegated_grants"
    user_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(24), primary_key=True)
    product: Mapped[str] = mapped_column(String(24), primary_key=True)
    operations: Mapped[str] = mapped_column(String(64), nullable=False)


def valid_grant(role, product, operations):
    definition = PROFILES.get(role)
    chosen = frozenset(operations)
    return (definition is not None and product in SCOPES and "read" in chosen and (role != "director" or product == "all")
            and chosen <= definition.operations and (product == "all" or (chosen == {"read"} and bool(
                definition.sections & {"technical", "finance"}))))


def grants_for(user_id):
    try:
        with session_factory()() as db:
            return tuple((g.role, g.product, frozenset(g.operations.split(","))) for g in db.scalars(
                select(DelegatedGrant).where(DelegatedGrant.user_id == user_id)))
    except SQLAlchemyError:
        return ()



# Rules are deliberately explicit; no wildcard over /admin or all GET routes.
# An unclassified route is denied until reviewed. Dynamic segments match ONE
# path segment only; product scope is resolved from the actual path/query.
RULES = []


def rule(method, pattern, section, operation="read", product=None):
    RULES.append((method, re.compile(pattern + r"\Z"), section, operation, product))


for path in ("/admin/management", "/admin/attention"):
    rule("GET", path, "management")
for path in ("/support/growth", "/support/growth/attention", "/support/growth/[^/]+/files/[^/]+"):
    rule("GET", path, "sales", "export" if "/files/" in path else "read")
for path, operation in (("status", "edit"), ("next-step", "edit"), ("planning", "edit"),
                        ("links", "create"), ("files", "create"), ("create-project", "create")):
    rule("POST", "/support/growth/[^/]+/" + path, "sales", operation)
for path in ("/support/desk", "/support/desk/[^/]+", "/ops/telegram-support",
             "/ops/telegram-support/clients", "/ops/telegram-support/connection", "/ops/telegram-support/[^/]+"):
    rule("GET", path, "support")
for path, op in (("transition", "edit"), ("reply", "create")):
    rule("POST", "/support/desk/[^/]+/" + path, "support", op)
rule("POST", "/ops/telegram-support/[^/]+/reply", "support", "create")

for path in ("/support/projects", "/support/projects/[^/]+", "/support/projects/[^/]+/drafts"):
    rule("GET", path, "projects")
rule("GET", "/support/projects/[^/]+/(drafts/[^/]+|attachments/[^/]+)", "projects", "export")
for path, op in (("assignment", "edit"), ("status", "edit"), ("milestones", "create"),
                 ("milestones/[^/]+", "edit"), ("tasks", "create"), ("tasks/[^/]+/(schedule|status)", "edit"),
                 ("tasks/[^/]+/time", "create"), ("schedule/(calendar|baseline)", "edit"),
                 ("messages", "create"), ("attachments", "create"), ("documents", "create"),
                 ("team", "edit")):
    rule("POST", "/support/projects/[^/]+/" + path, "projects", op)

for path in ("/admin/analytics", "/admin/reports/treasury", "/admin/reports/bank-reconciliation"):
    rule("GET", path, "accounting")
rule("GET", "/admin/analytics/[^/]+/export.csv", "accounting", "export")
rule("GET", "/admin/reports/bank-reconciliation/template.csv", "accounting", "export")
for path, op in (("books", "create"), ("[^/]+/entries", "create"), ("[^/]+/import-payment", "create"),
                 ("[^/]+/[^/]+/tax", "edit"), ("[^/]+/[^/]+/reverse", "remove"), ("[^/]+/close", "edit")):
    rule("POST", "/admin/analytics/" + path, "accounting", op)
for path, op in (("accounts", "create"), ("[^/]+/snapshot", "create"), ("[^/]+/plans", "create"),
                 ("[^/]+/plans/[^/]+/resolve", "edit")):
    rule("POST", "/admin/reports/treasury/" + path, "accounting", op)
rule("POST", "/admin/reports/bank-reconciliation", "accounting", "edit")
rule("GET", "/admin/finance", "finance", product="finance_query")
for path in ("/admin/reports/order-economics", "/admin/reports/order-quality", "/admin/reports/stars"):
    rule("GET", path, "finance")
rule("GET", "/support/projects/[^/]+/finance", "finance")
for path, op in (("plan", "edit"), ("budget/direct", "edit"), ("budget/rate", "edit"),
                 ("entries", "create"), ("entries/[^/]+/reverse", "remove")):
    rule("POST", "/support/projects/[^/]+/finance/" + path, "finance", op)

for path in ("/support/growth/campaigns", "/support/growth/performance"):
    rule("GET", path, "marketing")
    rule("POST", path, "marketing", "create")
rule("POST", "/support/growth/performance/food-link", "marketing", "create")

for path in ("/admin/fleet", "/admin/fleet/registry", "/admin/fleet/control", "/admin/swarms",
             "/admin/bots/api", "/admin/bots/api/openapi.json", "/admin/fleet/monitoring-snapshot",
             "/admin/sites"):
    rule("GET", path, "technical")
rule("GET", "/admin/fleet/(?P<bot>food_porn|web_factory)/passport", "technical", product="bot")
rule("GET", "/admin/fleet/observed/(?P<bot>numerologicsbot)/passport", "technical", product="bot")
rule("GET", "/admin/fleet/food_porn/(presentation|channels)", "technical", product="food_porn")
rule("GET", "/admin/fleet/food_porn/commerce", "finance", product="food_porn")
rule("GET", "/admin/sites/gen-os", "technical", product="gen-os")
rule("GET", "/admin/sites/numerology", "technical", product="numerologicsbot")

for path in ("/support/creative", "/support/creative/[^/]+/[^/]+", "/support/content",
             "/support/content/new", "/support/content/[^/]+", "/support/content/entries/[^/]+",
             "/support/content/entries/[^/]+/media/[^/]+/[^/]+"):
    rule("GET", path, "content")
for path, op in (("entries", "create"), ("entries/[^/]+/save", "edit"), ("entries/[^/]+/media", "create"),
                 ("entries/[^/]+/publish", "edit"), ("entries/[^/]+/archive", "remove"),
                 ("entries/[^/]+/media/remove", "remove"), ("[^/]+/(save|publish|restore)", "edit")):
    rule("POST", "/support/content/" + path, "content", op)
rule("POST", "/support/creative/[^/]+/[^/]+/(save|publish|restore)", "content", "edit")


def _one(query, key, default=""):
    values = query.get(key, [default])
    return values[0] if len(values) == 1 else None


def requirements(method, path, query):
    path = path.rstrip("/") or "/"
    # Report kinds are independent views; summary combines domains. Do not let
    # a caller change a query parameter to escape a delegated role.
    if method == "GET" and re.fullmatch(r"/admin/reports(?:/export/(?:csv|xlsx|pdf))?", path):
        kind = _one(query, "kind", "summary")
        if kind not in {"summary", "finance", "accounting", "management", "technical"}:
            return None
        if kind == "summary":
            sections = {"management", "technical", "finance", "accounting"}
        else:
            sections = {kind}
        return sections, "export" if "/export/" in path else "read", None
    for verb, pattern, section, operation, product in RULES:
        match = pattern.fullmatch(path)
        if verb != method or match is None:
            continue
        if product == "bot":
            product = match.group("bot")
        elif product == "finance_query":
            product = _one(query, "bot")
            if product is None:
                return None
            if not product:
                product = None
            elif product not in SCOPES or product == "all":
                return None
        if path in ("/admin/reports/order-economics", "/admin/reports/order-quality", "/admin/reports/treasury"):
            kind = _one(query, "format") if path != "/admin/reports/treasury" else _one(query, "export")
            if kind is None:
                return None
            if kind in {"csv", "xlsx"}:
                operation = "export"
        return {section}, operation, product
    return None


def permitted(grants, method, path, query=None):
    query = query or {}
    active = tuple((role, scope, ops) for role, scope, ops in grants if valid_grant(role, scope, ops))
    if not active:
        return False
    if method == "GET" and (path.rstrip("/") in {"/admin", "/admin/dashboard", "/admin/roles"}):
        return True
    req = requirements(method, path, query)
    if req is None:
        return False
    sections, operation, product = req
    return all(any(section in PROFILES[role].sections and operation in ops
                   and (scope == "all" or (product is not None and scope == product))
                   for role, scope, ops in active) for section in sections)


def request_allowed(grants, request):
    return permitted(grants, request.method, request.url.path, parse_qs(request.url.query, keep_blank_values=True))


def global_director(grants):
    return any(role == "director" and scope == "all" and valid_grant(role, scope, ops)
               for role, scope, ops in grants)


LINKS = (
    ("/admin/management", "Управленческие показатели"),
    ("/admin/attention", "Что требует внимания"),
    ("/support/growth", "Заявки и продажи"),
    ("/support/desk", "Поддержка"),
    ("/ops/telegram-support", "Telegram-поддержка"),
    ("/support/projects", "Проекты и задачи"),
    ("/admin/finance", "Финансы ботов"),
    ("/admin/reports?kind=summary", "Сводный отчёт"),
    ("/admin/reports?kind=finance", "Финансовый отчёт"),
    ("/admin/reports?kind=accounting", "Бухгалтерский отчёт"),
    ("/admin/reports?kind=management", "Управленческий отчёт"),
    ("/admin/reports?kind=technical", "Технический отчёт"),
    ("/admin/analytics", "Реестр операций"),
    ("/admin/reports/treasury", "Платёжный календарь"),
    ("/admin/reports/order-economics", "Экономика заказов"),
    ("/admin/reports/order-quality", "Качество заказов"),
    ("/admin/reports/stars", "Stars и WhiteBIT"),
    ("/support/growth/campaigns", "Кампании"),
    ("/support/growth/performance", "Аналитика продвижения"),
    ("/admin/fleet", "Мониторинг ботов"),
    ("/admin/fleet/registry", "Реестр ботов"),
    ("/admin/fleet/food_porn/passport", "Паспорт Food_Porn"),
    ("/admin/fleet/food_porn/presentation", "Контент Food_Porn"),
    ("/admin/fleet/food_porn/channels", "Каналы Food_Porn"),
    ("/admin/fleet/web_factory/passport", "Паспорт Web Factory"),
    ("/admin/sites", "Сайты и порталы"),
    ("/admin/sites/numerology", "Numerology"),
    ("/admin/sites/gen-os", "GEN-OS"),
    ("/admin/bots/api", "Документация API"),
    ("/support/content", "Управление контентом"),
    ("/support/creative", "Творческая студия"),
    *((f"/admin/finance?bot={key}", f"Финансы {label}") for key, label in SCOPES.items() if key != "all"),
)


def destinations(grants):
    result = []
    for url, title in LINKS:
        parsed = urlsplit(url)
        if permitted(grants, "GET", parsed.path, parse_qs(parsed.query)):
            result.append((url, title))
    return result
