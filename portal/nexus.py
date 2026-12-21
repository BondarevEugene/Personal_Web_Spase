"""Owner-only archived Nexus checks; no production or client data."""
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType

from io import BytesIO
import os
from uuid import UUID


@dataclass(frozen=True)
class Node:
    label: str
    purpose: str
    x: int
    y: int
    parents: tuple[str, ...] = ()
    protocol: str | None = None
    archived: bool = False


NODES = MappingProxyType({
    "core": Node("Ядро HR", "Отсюда начинается расчёт. Проверки работают на фиксированных примерах, отдельно от GEN-OS и клиентских данных.",
                 50, 15),
    "matrix": Node("Психоматрица", "Строит таблицу частот цифр по историческому алгоритму v8.2.",
                   20, 38, ("core",), "matrix"),
    "archetype": Node("Архетип", "Показывает архивную трактовку числа всей даты.",
                      50, 38, ("core",), "archetype"),
    "pair": Node("Аркан пары", "Показывает символический аркан по двум дням рождения. Без процента совместимости.",
                 80, 38, ("core",), "pair"),
    "pdf": Node("PDF-отчёт", "Объединяет результаты в скачиваемый отчёт.",
                50, 63, ("matrix", "archetype", "pair"), "pdf"),
    "profile": Node("Личный терминал", "Архивный Nexus v8.5. Личный кабинет и история пока не подключены.",
                    20, 84, ("matrix",), archived=True),
    "admin": Node("Forge / админка", "Редактор и запуск пользовательских модулей выключены. Этот узел только обозначает архивную часть.",
                  80, 84, ("pair",), archived=True),
})


NOTICE = (
    "Архив Genesis HR: нумерологические расчёты не являются психологической "
    "диагностикой. Nexus не связан с клиентскими профилями GEN-OS."
)


def is_nexus_owner(customer) -> bool:
    """Deny by default; organization owners and other operators are not granted access."""
    configured = os.getenv("OMNI_NEXUS_OWNER_ID", "").strip()
    if customer is None or not customer.is_active:
        return False
    try:
        owner = UUID(configured)
        current = UUID(customer.id)
    except (ValueError, TypeError, AttributeError):
        return False
    return owner.int != 0 and owner == current


def reduce_number(number: int) -> int:
    while number >= 10:
        number = sum(map(int, str(number)))
    return number


def legacy_matrix(birth: date) -> tuple[str, ...]:
    digits = birth.strftime("%d%m%Y")
    n1 = sum(map(int, digits))
    n2 = sum(map(int, str(n1)))
    n3 = abs(n1 - 2 * int(str(birth.day)[0]))
    n4 = sum(map(int, str(n3)))
    raw = f"{digits}{n1}{n2}{n3}{n4}"
    return tuple(str(digit) * raw.count(str(digit)) for digit in range(1, 10))


def run_protocol(protocol: str) -> dict[str, bool | str]:
    """Four curated fixture checks, not a gateway to the original app or Forge."""
    birth = date(2020, 10, 1)
    if protocol == "matrix":
        actual = legacy_matrix(birth)
        return {"ok": actual == ("11", "22", "", "44", "", "66", "", "", ""),
                "detail": " / ".join(value or "—" for value in actual)}
    if protocol == "archetype":
        number = reduce_number(birth.day + birth.month + birth.year)
        return {"ok": number == 6, "detail": f"Архетип: {number}"}
    if protocol == "pair":
        pair = reduce_number(birth.day) + reduce_number(date(2000, 10, 8).day)
        return {"ok": pair == 9, "detail": f"Аркан пары: {pair}"}
    if protocol == "pdf":
        # Uses the same renderer as the archived HR app, never its public routes or storage.
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen.canvas import Canvas

        output = BytesIO()
        document = Canvas(output, pagesize=A4, pageCompression=1)
        document.setTitle("Nexus fixture - archived Genesis HR")
        document.drawString(42, 780, f"Fixed fixture date: {birth.isoformat()}")
        document.drawString(42, 760, " / ".join(cell or "-" for cell in legacy_matrix(birth)))
        document.save()
        payload = output.getvalue()
        return {"ok": payload.startswith(b"%PDF-") and payload.rstrip().endswith(b"%%EOF")
                      and len(payload) > 1000, "detail": f"Тестовый PDF: {len(payload)} байт"}
    raise ValueError("Unknown Nexus protocol")
