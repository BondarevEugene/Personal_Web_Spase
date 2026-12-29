"""Measured order funnel, delivery acknowledgement and operating review."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from portal.reporting_order_economics import PAYMENTS, PRODUCTS, read_signed
from portal.reporting_schema import Table

PATH = "/internal/omni/v1/order-quality"
EVENTS = {"start": "Команды /start", "menu_click": "Нажатия «Меню»",
          "gift_click": "Нажатия «Подарок»", "book_click": "Нажатия «Книга»"}
DELIVERY = {"confirmed": "Отправка подтверждена", "uncertain": "Нужна сверка", "no_evidence": "Нет подтверждения"}
PROBLEMS = {"none": "Нет записанной проблемы", "production_failure": "Ошибка производства",
            "stale_queue": "Очередь требует проверки", "delivery_review": "Сверить отправку"}
# Internal review thresholds, not promised delivery SLA or observed failure.
REVIEW_SECONDS = {"menu": 1800, "gift": 7200, "gift_video": 7200, "gift_bundle": 7200, "little_legend": 172800}
Count = Annotated[int, Field(ge=0, le=10**9)]


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reference: str = Field(pattern=r"^[0-9a-f]{24}$")
    created_day: date
    product: Literal["menu", "gift", "gift_video", "gift_bundle", "gift_other", "legacy_gift", "little_legend"]
    payment: Literal["uah", "stars", "free", "unverified"]
    ready_evidence: bool
    delivery: Literal["confirmed", "uncertain", "no_evidence"]
    problem: Literal["none", "production_failure", "stale_queue", "delivery_review"]
    retries: Count | None
    paid_age_seconds: Count | None
    payment_to_delivery_seconds: Count | None

    @model_validator(mode="after")
    def check(self):
        if self.payment not in {"uah", "stars"} and self.paid_age_seconds is not None:
            raise ValueError("Inconsistent payment timestamp")
        if self.delivery == "confirmed" and not self.ready_evidence:
            raise ValueError("Delivery without output evidence")
        if self.payment_to_delivery_seconds is not None and (
            self.delivery != "confirmed" or self.paid_age_seconds is None
            or self.payment_to_delivery_seconds > self.paid_age_seconds
        ):
            raise ValueError("Inconsistent delivery timestamp")
        return self


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    day: date
    event: Literal["start", "menu_click", "gift_click", "book_click"]
    count: Annotated[int, Field(gt=0, le=10**9)]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    new: Count
    with_order: Count
    paid: Count
    delivered: Count

    @model_validator(mode="after")
    def nested(self):
        if not self.new >= self.with_order >= self.paid >= self.delivered:
            raise ValueError("Inconsistent registration cohort")
        return self


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    product: Literal["food_porn"]
    from_day: date
    through_day: date
    generated_at: datetime
    rows: list[Order] = Field(max_length=500)
    signals: list[Signal] = Field(max_length=360)
    registration: Registration

    @model_validator(mode="after")
    def verify_cohort(self):
        if len({r.reference for r in self.rows}) != len(self.rows):
            raise ValueError("Duplicate order")
        if len({(r.day, r.event) for r in self.signals}) != len(self.signals):
            raise ValueError("Duplicate signal")
        if any(not self.from_day <= day <= self.through_day for day in
               [r.created_day for r in self.rows] + [s.day for s in self.signals]):
            raise ValueError("Wrong cohort")
        return self


def read(period):
    return read_signed(period, PATH, Evidence)


def paid(row):
    return row.payment in {"uah", "stars"}


def hours(seconds):
    return (Decimal(seconds) / 3600).quantize(Decimal("0.01")) if seconds is not None else None


def quantile(samples, percentile):
    if not samples:
        return None
    i = (len(samples) * percentile + 99) // 100 - 1
    return sorted(samples)[i]


def late(row):
    threshold = REVIEW_SECONDS.get(row.product)
    return (paid(row) and row.delivery != "confirmed" and threshold is not None
            and row.paid_age_seconds is not None and row.paid_age_seconds >= threshold)


def retry_label(row):
    if row.product == "menu":
        return "Ручные перезапуски CRM"
    if row.product == "little_legend":
        return "Повторные lease-захваты"
    return "Нет измерения"


def summarize(evidence):
    cards, review, details = [], [], []
    for product, name in PRODUCTS.items():
        orders = [r for r in evidence.rows if r.product == product]
        paid_orders = [r for r in orders if paid(r)]
        ready = [r for r in paid_orders if r.ready_evidence]
        delivered = [r for r in paid_orders if r.delivery == "confirmed"]
        samples = [r.payment_to_delivery_seconds for r in delivered if r.payment_to_delivery_seconds is not None]
        late_orders = [r for r in orders if late(r)]
        problems = [r for r in orders if r.problem != "none"]
        card = {"name": name, "orders": len(orders), "paid": len(paid_orders), "ready": len(ready),
                "delivered": len(delivered), "late": len(late_orders), "problems": len(problems),
                "sample": len(samples), "p50": hours(quantile(samples, 50)), "p90": hours(quantile(samples, 90))}
        cards.append(card)
        for row in orders:
            if row.problem != "none" or late(row):
                action = {
                    "production_failure": "Открыть диагностику заказа; проверить последний неуспешный этап.",
                    "stale_queue": "Проверить worker и lease; не запускать параллельно.",
                    "delivery_review": "Сопоставить подтверждение провайдера и запись отправки. Не пересылать вслепую.",
                    "none": "Проверить статус и незавершённые действия клиента. Нет подтверждения, не доказанный сбой.",
                }[row.problem]
                review.append((name, row.reference, PROBLEMS[row.problem] if row.problem != "none" else "Просрочен контроль",
                               hours(row.paid_age_seconds), action))
            details.append((row.created_day.isoformat(), name, row.reference, PAYMENTS[row.payment],
                            "Есть" if row.ready_evidence else "Нет доказательства", DELIVERY[row.delivery],
                            PROBLEMS[row.problem], retry_label(row), row.retries, hours(row.paid_age_seconds),
                            hours(row.payment_to_delivery_seconds)))
    review.sort(key=lambda r: (r[3] is not None, r[3] or Decimal(0)), reverse=True)
    details.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    registration = evidence.registration
    funnel = [("Новые записи клиентов", registration.new), ("Создали заказ в периоде", registration.with_order),
              ("Есть подтверждённая оплата", registration.paid), ("Есть подтверждённая отправка оплаченного заказа", registration.delivered)]
    signals = []
    for event, label in EVENTS.items():
        rows = [s for s in evidence.signals if s.event == event]
        signals.append((label, sum(s.count for s in rows) if rows else None, len(rows),
                        min((s.day.isoformat() for s in rows), default=None),
                        max((s.day.isoformat() for s in rows), default=None)))
    tables = [
        Table("management", "Воронка новых клиентов", "Подписанный Food_Porn", "Уникальные новые клиентские записи "
              "по дате создания; заказ создан в том же интервале, подтверждение оплаты/выдачи до момента запроса. "
              "Не воронка всех посетителей, не повторные покупатели.", ("Этап", "Клиентов"),
              tuple(funnel)),
        Table("management", "Сигналы входа Telegram", "Анонимные ежедневные счётчики",
              "Число записанных событий, а не людей. Повторы входят в счётчик, пропущенные события неизвестны. "
              "До появления измерений нет данных; не делить это число на регистрации.",
              ("Действие", "Событий", "Дней с событиями", "Первый день", "Последний день"), tuple(signals)),
        Table("management", "Воронка заказов по продуктам", "Подписанный Food_Porn",
              "Когорта по созданию заказов, до момента запроса. «Готов» — запись о результате; «выдан» — записанное "
              "подтверждение отправки, не гарантия прочтения. Вложенные этапы для оплаченных заказов.",
              ("Продукт", "Создано", "Оплачено", "Оплачено с результатом", "Оплачено и выдано", "Контроль срока",
               "Проблемы", "Замеров времени", "Медиана ч", "P90 ч"),
              tuple(tuple(c[k] for k in ("name", "orders", "paid", "ready", "delivered", "late", "problems", "sample", "p50", "p90")) for c in cards)),
        Table("management", "Очередь внимания", "Статусы и доказательства",
              "Порог внутренней проверки: меню 30 минут, подарок 2 часа, книга 48 часов после подтверждённой оплаты. "
              "Не SLA. У старых коллажей и нераспознанного типа нет надёжного журнала выдачи, срок не оценивается.",
              ("Продукт", "Код", "Причина", "Возраст оплаты ч", "Следующее действие"), tuple(review)),
        Table("management", "Карточки заказов", "Подписанный Food_Porn",
              "Повторные ручные команды CRM и повторные захваты книги — не число AI-повторов. "
              "Время от оплаты до первого известного подтверждения отправки, не чистое время рендера. "
              "Для подарков изменяемое время статуса не используем в длительности.",
              ("Дата", "Продукт", "Код", "Оплата", "Результат", "Выдача", "Диагностика", "Тип повторов", "Повторов",
               "Возраст оплаты ч", "Оплата → отправка ч"), tuple(details)),
    ]
    return tables, cards, funnel
