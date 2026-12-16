"""Tenant-scoped Markdown suggestions, separate from versioned project documents."""

from dataclasses import dataclass
from string import punctuation
from unicodedata import category

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from portal.client_projects import customer_project, operator_project
from portal.db import session_factory
from portal.routes import current_customer, form_page
from portal.security import secure_request
from portal.support_admin import require_operator

router = APIRouter(tags=["Project document drafts"])


@dataclass(frozen=True)
class Draft:
    title: str
    purpose: str
    body: str


DRAFTS = {
    "project-brief": Draft(
        "Бриф и черновик ТЗ",
        "Описать задачу и согласовать, что входит в первую версию.",
        "## Зачем нужен проект\n"
        "- Проблема: [что сегодня не получается]\n"
        "- Пользователи: [кто будет работать с системой]\n"
        "- Результат: [как поймём, что задача решена]\n\n"
        "## Что делаем\n"
        "- Входит: [сценарии и функции]\n"
        "- Не входит: [что оставляем за рамками]\n"
        "- Данные и интеграции: [источники и ограничения; без паролей]\n\n"
        "## Как проверяем\n"
        "- Критерии приёмки: [проверяемые условия]\n"
        "- Открытые вопросы: [вопрос / кто уточняет]\n",
    ),
    "decision-log": Draft(
        "Журнал решений",
        "Сохранить, что решили, почему и кто продолжает работу.",
        "## [Дата] — [Название решения]\n"
        "- Вопрос: [что нужно решить]\n"
        "- Варианты: [что рассматривали]\n"
        "- Решение и причина: [выбор и аргументы]\n"
        "- Последствия: [сроки, объём, стоимость, риски]\n"
        "- Ответственный: [роль или имя]\n"
        "- Статус: [на обсуждении / принято / пересмотрено]\n"
        "- Следующий шаг: [действие и срок]\n\n"
        "Для следующего решения скопируйте блок и укажите новую дату.\n",
    ),
    "change-request": Draft(
        "Запрос на изменение",
        "Понять влияние новой просьбы до изменения плана.",
        "## Что меняется\n"
        "- Сейчас: [договорённость или текущее поведение]\n"
        "- Предложение: [что нужно изменить и зачем]\n"
        "- Проверка результата: [критерий приёмки]\n\n"
        "## Что затрагивает\n"
        "- Объём: [задачи или этапы]\n"
        "- Сроки: [что сдвигается и почему]\n"
        "- Стоимость и риски: [оценка или что ещё проверить]\n\n"
        "## Решение\n"
        "- Статус: [на рассмотрении / согласовано / отклонено]\n"
        "- Кто подтверждает: [роль / имя]\n"
        "- Если согласовано: [где обновить ТЗ и план]\n",
    ),
    "acceptance-checklist": Draft(
        "Чек-лист проверки и приёмки",
        "Проверить ключевые сценарии и записать замечания.",
        "## Что проверяем\n"
        "- Версия или ссылка: [версия / среда]\n"
        "- Проверяющий и дата: [кто / когда]\n\n"
        "## Чек-лист\n"
        "- [ ] Основной сценарий: [действие → ожидаемый результат]\n"
        "- [ ] Ошибочный ввод: [действие → понятное сообщение]\n"
        "- [ ] Права доступа: [что доступно каждой роли]\n"
        "- [ ] Мобильная версия или доступность: [что проверяем]\n\n"
        "## Итог\n"
        "- Замечания: [как повторить / что получили / важность]\n"
        "- Статус: [не проверено / нужно исправить / проверено]\n"
        "- Следующая проверка: [кто / когда]\n",
    ),
    "status-report": Draft(
        "Короткий отчёт о статусе",
        "Показать прогресс, риски и ближайший шаг.",
        "## [Период]\n"
        "- Статус: [по плану / есть риск / требуется решение]\n"
        "- Сделано: [как проверить результат]\n"
        "- Следующий этап: [результат и ожидаемая дата]\n"
        "- Сроки: [план / текущий прогноз / причина расхождения]\n"
        "- Риски и блокеры: [что мешает / кто помогает]\n"
        "- Нужно от клиента: [вопрос, материал или подтверждение]\n",
    ),
    "handover-guide": Draft(
        "Передача проекта и памятка по эксплуатации",
        "Передать доступы, порядок запуска и поддержку без секретов в файле.",
        "## Что передаём\n"
        "- Результат и версия: [что готово]\n"
        "- Рабочие материалы: [ссылки, репозиторий, документация]\n"
        "- Доступы: [кому выдать и каким безопасным способом]\n\n"
        "## Как пользоваться и обслуживать\n"
        "- Первый запуск: [короткие шаги]\n"
        "- Проверка работы: [как убедиться, что всё в порядке]\n"
        "- Резервное копирование и восстановление: [кто и как]\n"
        "- Обращение за помощью: [канал и ответственный]\n"
        "- Известные ограничения: [что важно учитывать]\n\n"
        "Пароли, токены и закрытые ключи в этот файл не вносите.\n",
    ),
}

# Escape markup only on the untrusted project name; static draft bodies use Markdown.
_MARKDOWN_ESCAPE = {ord(c): "\\" + c for c in punctuation}
_DRAFT_NOTICE = "Черновик для заполнения. Не договор, не акт и не утверждённый документ."


def project_title_for_draft(title: str) -> str:
    """Render the name as a single plain line without hidden formatting characters."""
    clean = "".join(" " if c.isspace() else c for c in title if category(c) not in {"Cf", "Cs"})
    clean = "".join(c for c in clean if category(c) != "Cc")
    return " ".join(clean.split())[:160] or "Проект"


def render_draft(draft: Draft, project_title: str) -> str:
    title = project_title_for_draft(project_title).translate(_MARKDOWN_ESCAPE)
    return f"# {draft.title}\n\n{_DRAFT_NOTICE}\n\nПроект: {title}\n\n{draft.body}"


def _response_headers() -> dict[str, str]:
    return {"Cache-Control": "no-store", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff"}


def _serve_drafts(request: Request, project_id: str, *, staff: bool, slug: str | None = None):
    secure_request(request)
    with session_factory()() as db:
        if staff:
            user = require_operator(request, db)
            project = operator_project(db, project_id)
            project_url = "/support/projects/" + project.id
        else:
            user = current_customer(request, db)
            if user is None:
                return RedirectResponse("/account/login", status_code=303, headers=_response_headers())
            project = customer_project(db, user, project_id)
            project_url = "/account/projects/" + project.id

        if slug is not None:
            draft = DRAFTS.get(slug)
            if draft is None:
                raise HTTPException(404, "Черновик не найден")
            return Response(
                render_draft(draft, project.title), media_type="text/plain",
                headers={
                    **_response_headers(),
                    "Content-Disposition": f'attachment; filename="omnifactory-{slug}-draft.md"',
                },
            )

        response = form_page(
            request, "project_draft_kit.html", user=user, project_url=project_url,
            project_title=project_title_for_draft(project.title), draft_notice=_DRAFT_NOTICE,
            draft_cards=[(key, draft, draft.body) for key, draft in DRAFTS.items()],
        )
        response.headers.update(_response_headers())
        return response


@router.get("/account/projects/{id}/drafts", response_class=HTMLResponse)
def client_draft_kit(request: Request, id: str):
    return _serve_drafts(request, id, staff=False)


@router.get("/account/projects/{id}/drafts/{slug}")
def client_draft_download(request: Request, id: str, slug: str):
    return _serve_drafts(request, id, staff=False, slug=slug)


@router.get("/support/projects/{id}/drafts", response_class=HTMLResponse)
def operator_draft_kit(request: Request, id: str):
    return _serve_drafts(request, id, staff=True)


@router.get("/support/projects/{id}/drafts/{slug}")
def operator_draft_download(request: Request, id: str, slug: str):
    return _serve_drafts(request, id, staff=True, slug=slug)
