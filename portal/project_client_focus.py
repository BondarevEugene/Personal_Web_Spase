"""Client-facing next step derived from the existing approval workflow."""
from dataclasses import dataclass

from sqlalchemy import select

from portal.models import ClientProjectEvent


@dataclass(frozen=True)
class ProjectFocus:
    title: str
    hint: str
    link: str = ""
    label: str = ""
    document_id: str | None = None
    ready_to_accept: bool = False
    document_name: str = ""
    document_version: int | None = None


def project_focus(state: str, role: str, latest: dict, approved: set[str], progress: dict) -> ProjectFocus:
    if state == "accepted":
        return ProjectFocus("Проект принят", "Документы и материалы передачи остаются доступны.",
                            "#project-archive", "Открыть архив")
    if state == "cancelled":
        return ProjectFocus("Проект отменён", "Ранее опубликованные материалы остаются доступны.",
                            "#project-documents", "Открыть документы")
    spec, delivery = latest.get("specification"), latest.get("delivery")
    document, name = (None, "")
    if spec is not None and spec.id not in approved:
        document, name = spec, "Техническое задание"
    elif state == "review" and delivery is not None and delivery.id not in approved:
        document, name = delivery, "Описание результата"
    if document is not None:
        return ProjectFocus(
            "Согласуйте документ" if role == "owner" else "Документ ждёт согласования владельца",
            "", f"#project-doc-{document.id}", "Посмотреть версию", document.id,
            document_name=name, document_version=document.version,
        )
    if state == "review":
        if delivery is None:
            return ProjectFocus("Ожидается описание результата", "Студия ещё не опубликовала материалы приёмки.",
                                "#project-documents", "Открыть документы")
        if not progress["total"] or progress["completed"] != progress["total"]:
            return ProjectFocus("Не все этапы закрыты", "Приёмка станет доступна, когда студия закроет этапы.",
                                "#project-stages", "Посмотреть этапы")
        return ProjectFocus(
            "Результат готов к приёмке" if role == "owner" else "Приёмку подтверждает владелец",
            "Актуальные документы согласованы, этапы закрыты.",
            "#project-acceptance", "Открыть приёмку", ready_to_accept=role == "owner",
        )
    if state == "requested":
        return ProjectFocus("Студия рассматривает запрос",
                            "Пока можно добавить вводные, примеры или материалы.",
                            "#project-files", "Добавить материалы")
    if state == "planning":
        return ProjectFocus("Проект планируется", "Объём и этапы работы появятся после согласования.",
                            "#project-stages", "Посмотреть этапы")
    if state == "paused":
        return ProjectFocus("Работа на паузе", "Если у вас есть уточнение, оставьте его в обсуждении проекта.",
                            "#project-dialogue", "Открыть обсуждение")
    return ProjectFocus("Проект в работе", "Проверяйте ход этапов и новые документы в кабинете.",
                        "#project-stages", "Посмотреть этапы")


def client_messages(db, project_id: str):
    """Bounded, chronological preview of the existing project conversation."""
    items = db.scalars(select(ClientProjectEvent).where(
        ClientProjectEvent.project_id == project_id,
        ClientProjectEvent.event_type == "project_message",
    ).order_by(ClientProjectEvent.created_at.desc(), ClientProjectEvent.id.desc()).limit(12)).all()
    return list(reversed(items))
