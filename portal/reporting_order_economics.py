"""Order evidence and explicit pricing scenarios, not a settlement ledger."""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from portal import bot_finance
from portal.reporting_schema import Period, Table

PATH = "/internal/omni/v1/order-economics"
MAX_BYTES = 512 * 1024
PRODUCTS = {"menu": "Меню", "gift": "Карта желаний", "gift_video": "Видеоистория",
            "gift_bundle": "Карта желаний + видео", "gift_other": "Покупка без типа",
            "legacy_gift": "Карта желаний (старые заказы)", "little_legend": "Little Legend"}
PAYMENTS = {"uah": "Оплата подтверждена (UAH)", "stars": "Оплата подтверждена (Stars)",
            "free": "Бесплатный / VIP", "unverified": "Подтверждения нет"}
STATES = {"completed": "Готов по статусу", "failed": "Ошибка", "cancelled": "Отменён", "refunded": "Возврат",
          "in_progress": "В работе", "other": "Не определено"}
Money = Annotated[str, Field(pattern=r"^\d{1,12}(\.\d{1,6})?$", max_length=19)]
Count = Annotated[int, Field(ge=0, le=200000)]
ZERO = Decimal(0)


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reference: str = Field(pattern=r"^[0-9a-f]{24}$")
    created_day: date
    product: Literal["menu", "gift", "gift_video", "gift_bundle", "gift_other", "legacy_gift", "little_legend"]
    state: Literal["completed", "failed", "cancelled", "refunded", "in_progress", "other"]
    payment: Literal["uah", "stars", "free", "unverified"]
    gross_uah: Money | None
    stars: Count | None
    estimated_usd: Money | None
    estimated_uah: Money | None
    confirmed_usd: Money | None
    operations: Count
    duplicate_logs: Count
    unidentified_logs: Count
    writer_retries: Count | None
    unreconciled_jobs: Count | None

    @model_validator(mode="after")
    def evidence(self):
        if (self.payment == "uah") != (self.gross_uah is not None):
            raise ValueError("Bad receipt")
        if (self.payment == "stars") != (self.stars is not None):
            raise ValueError("Bad Stars receipt")
        if self.gross_uah is not None and Decimal(self.gross_uah) <= 0 or self.stars == 0:
            raise ValueError("Invalid receipt amount")
        if (self.estimated_usd is None) != (self.estimated_uah is None):
            raise ValueError("Incomplete estimate")
        if self.product == "little_legend":
            if self.estimated_uah is not None or self.duplicate_logs or self.unidentified_logs:
                raise ValueError("Incompatible cost method")
        elif self.confirmed_usd is not None or self.writer_retries is not None or self.unreconciled_jobs is not None:
            raise ValueError("Incompatible cost method")
        return self


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    product: Literal["food_porn"]
    from_day: date
    through_day: date
    generated_at: datetime
    rows: list[Order] = Field(max_length=500)

    @model_validator(mode="after")
    def unique(self):
        if len({r.reference for r in self.rows}) != len(self.rows):
            raise ValueError("Duplicate order")
        if any(not self.from_day <= r.created_day <= self.through_day for r in self.rows):
            raise ValueError("Incorrect cohort")
        return self


def read_signed(period: Period, path: str, evidence_model):
    sources = [s for s in bot_finance.source_configuration() if s.bot_key == "food_porn"]
    if len(sources) != 1:
        raise ValueError("Не подключён подписанный финансовый источник Food_Porn.")
    source = sources[0]
    target = f"{path}?from_day={period.first.isoformat()}&through_day={period.last.isoformat()}"
    stamp = str(int(time.time()))
    signature = hmac.new(source.read_key.encode("ascii"), f"{stamp}.GET.{target}".encode("ascii"), hashlib.sha256).hexdigest()
    try:
        with httpx.Client(timeout=httpx.Timeout(20, connect=3), trust_env=False, follow_redirects=False) as client, client.stream("GET", source.origin + target, headers={
                "X-Omni-Timestamp": stamp, "X-Omni-Signature": signature, "Accept": "application/json",
        }) as response:
            if response.status_code == 422:
                raise ValueError("Источник ограничивает выборку 500 заказами. Уменьшите период.")
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";")[0] != "application/json":
                raise ValueError("Источник вернул неподдерживаемый формат.")
            data = bytearray()
            for chunk in response.iter_bytes(chunk_size=16384):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise ValueError("Ответ слишком большой; уменьшите период.")
        evidence = evidence_model.model_validate_json(data)
        if (evidence.from_day != period.first or evidence.through_day != period.last
                or evidence.generated_at.tzinfo is None
                or abs(datetime.now(UTC) - evidence.generated_at) > timedelta(minutes=5)):
            raise ValueError("Источник вернул другой период или устаревший снимок.")
        return evidence
    except httpx.HTTPError:
        raise ValueError("Источник заказов недоступен. Проверьте подключение и версию Food_Porn.") from None


def read(period: Period):
    return read_signed(period, PATH, Evidence)


def d(value):
    return Decimal(value) if value is not None else None


def total(rows, field):
    values = [d(getattr(row, field)) for row in rows if getattr(row, field) is not None]
    return sum(values, ZERO) if values else None


def input_decimal(raw, maximum):
    if not re.fullmatch(r"[0-9]{1,8}([.,][0-9]{1,2})?", raw):
        raise ValueError("Введите числовые параметры сценария, до двух знаков после запятой.")
    value = Decimal(raw.replace(",", "."))
    if value > maximum:
        raise ValueError("Параметр сценария превышает допустимый предел.")
    return value


def price_scenario(raw_fee, raw_other, raw_margin):
    if not any((raw_fee, raw_other, raw_margin)):
        return None
    fee, other, margin = (input_decimal(raw_fee, Decimal(99)), input_decimal(raw_other, Decimal(10000000)),
                          input_decimal(raw_margin, Decimal(99)))
    if fee + margin >= 100:
        raise ValueError("Комиссия и целевая маржа в сумме должны быть меньше 100%.")
    return fee, other, margin


def price_floor(direct, scenario):
    fee, other, margin = scenario
    return ((direct + other) / (1 - (fee + margin) / 100)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def direct_contribution(row):
    if row.gross_uah is None or row.estimated_uah is None:
        return None
    return d(row.gross_uah) - d(row.estimated_uah)


def result_tables(evidence, scenario):
    summary, details, recommendations, prices = [], [], [], []
    for product, name in PRODUCTS.items():
        rows = [r for r in evidence.rows if r.product == product]
        tracked = [r for r in rows if r.estimated_uah is not None or r.confirmed_usd is not None]
        matched = [r for r in rows if direct_contribution(r) is not None]
        negative = [r for r in matched if direct_contribution(r) < 0]
        paid = [r for r in rows if r.payment in ("uah", "stars")]
        uncertain = [r for r in rows if r.payment == "unverified"]
        summary.append((name, len(rows), len(paid), len(tracked), total(rows, "gross_uah"),
                        total(rows, "stars"), total(rows, "estimated_uah"), total(rows, "confirmed_usd"),
                        total(uncertain, "estimated_uah"), len(negative), len(matched),
                        sum((direct_contribution(r) for r in matched), ZERO) if matched else None))
        if negative:
            recommendations.append((name, "Прямые расходы превышают оплату", len(negative),
                                    "Проверить генерацию, состав заказа и цену. Комиссии и остальные расходы только увеличивают риск."))
        if len(paid) > len([r for r in paid if r in tracked]):
            recommendations.append((name, "Оплаты без связанной стоимости", len([r for r in paid if r not in tracked]),
                                    "Восстановить привязку AI-операций; не принимать решение о марже на неполной выборке."))
        unresolved = sum(r.unreconciled_jobs or 0 for r in rows)
        if unresolved:
            recommendations.append((name, "Отправленные задания без списания", unresolved,
                                    "Сопоставить счета поставщика с идентификаторами заданий. Не запускать повторно ради сверки."))
        if uncertain and any(r in tracked for r in uncertain):
            recommendations.append((name, "Расходы без подтверждённой оплаты", len([r for r in uncertain if r in tracked]),
                                    "Проверить статус и платёж. Это риск, а не доказанный убыток."))
        if scenario is not None:
            # Conservative observed high cost, not a future guarantee or a
            # tariff recommendation from an incomplete sample.
            sample = [d(r.estimated_uah) for r in matched if r.state == "completed"
                      and d(r.estimated_uah) > 0 and r.duplicate_logs == 0 and r.unidentified_logs == 0
                      and product in {"menu", "gift", "legacy_gift"}]
            cost = max(sample) if len(sample) >= 5 else None
            prices.append((name, len(sample), cost, *scenario,
                           price_floor(cost, scenario) if cost is not None else None))
        for r in rows:
            contribution = direct_contribution(r)
            margin = (contribution / d(r.gross_uah) * 100).quantize(Decimal("0.01")) if contribution is not None else None
            details.append((r.created_day.isoformat(), name, r.reference, STATES[r.state], PAYMENTS[r.payment],
                            d(r.gross_uah), r.stars, d(r.estimated_uah), d(r.estimated_usd), d(r.confirmed_usd),
                            r.operations, r.writer_retries, r.unreconciled_jobs, r.duplicate_logs+r.unidentified_logs,
                            contribution, margin))
    tables = [
        Table("finance", "Экономика продуктов", "Подписанный Food_Porn API",
              "Заказы созданы в периоде, подтверждения и расходы на момент запроса. Не кассовый период. "
              "Затраты AI неполные; USD Little Legend не складываются с UAH. Вклад только по заказам с обеими величинами.",
              ("Продукт", "Заказов", "С оплатой", "С затратами", "Брутто UAH", "Stars", "AI оценка UAH",
               "AI подтверждено USD", "AI без подтверждения оплаты UAH", "Отрицательный вклад", "Сопоставлено",
               "Вклад до комиссий UAH"), tuple(summary)),
        Table("finance", "Что требует внимания", "Проверка фактов заказа", "Не бухгалтерское заключение.",
              ("Продукт", "Проблема", "Случаев", "Действие"), tuple(recommendations)),
        Table("finance", "Детализация заказов", "Подписанный Food_Porn API",
              "Псевдонимы вместо персональных данных. Оценки AI не счета провайдера; конвертация по записанному курсу "
              "(возможен резервный). Повторы writer — повторные захваты задания, не доказанные повторные списания. "
              "Комиссии, возвраты, прочая себестоимость неизвестны.",
              ("Дата", "Продукт", "Код", "Статус", "Оплата", "Брутто UAH", "Stars", "AI оценка UAH",
               "AI оценка USD", "AI подтверждено USD", "Операций", "Повторы writer", "Без счёта jobs",
               "Неоднозначные логи", "Вклад до комиссий UAH", "Вклад %"), tuple(details)),
    ]
    if scenario is not None:
        tables.append(Table("finance", "Сценарная нижняя цена", "Введите собственные условия",
                            "Максимум учтённой AI-оценки среди ≥5 завершённых оплаченных заказов, без неоднозначных логов. "
                            "Цена = (AI + остальные расходы) / (1 − комиссия − целевая маржа). "
                            "Не рекомендованный тариф без полной себестоимости и проверки выборки.",
                            ("Продукт", "Заказов в выборке", "AI максимум UAH", "Комиссия %", "Другие UAH",
                             "Маржа %", "Сценарная цена UAH"), tuple(prices)))
    return tables
