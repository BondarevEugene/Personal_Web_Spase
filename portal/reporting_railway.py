"""First-party Railway observability: fixed read queries, no raw logs or billing claims."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from automation.railway_inspection import RailwayInspectError, _query, inspect_binding
from portal.reporting_schema import Period, Table

WEB = ("6fcc8700-232c-4077-8ef9-d53393356d03", "e52f898a-7c63-4885-b73f-fa9349c6d105")
FOOD = ("2bfc3b91-9f9d-411b-ae91-97ad062b77bc", "28f96361-d5ce-41c2-8e7b-0e7151d3a160")
TARGETS = {
    "omni": ("OmniFactory", *WEB, "5d0f0b91-be1a-4931-b295-a32656b77653"),
    "numerology": ("Numerology Portal", *WEB, "91a9b95a-8f7c-4996-9fad-bdad15666d7e"),
    "numerology-bot": ("Numerology Bot", *WEB, "8783938c-d74b-484a-9e39-fef4fb443929"),
    "genos": ("GEN-OS", *WEB, "f373562c-8c44-4951-bc14-083a06c88cee"),
    "food": ("Food_Porn", *FOOD, "98e015e2-408f-4dd8-af5c-1e082fb4cb7a"),
    "little-legend": ("Little Legend", *FOOD, "2ab1cdee-dc4a-420a-ab09-7b1f99fa3bc8"),
}
QUERY = """query OmniRailql($environmentId: String!, $query: String!, $startDate: DateTime!,
                         $endDate: DateTime!, $stepSeconds: Int!) {
    railqlQuery(environmentId: $environmentId, query: $query, startDate: $startDate,
                endDate: $endDate, stepSeconds: $stepSeconds) {
      ... on RailqlSeriesResult {
        unit stepSeconds timestamps
        series { labels { key value } values }
        warnings { code }
      }
    }
}"""
DEPLOYMENTS = """query OmniDeploymentHistory($input: DeploymentListInput!, $first: Int) {
  deployments(input: $input, first: $first) { edges { node { id status createdAt } } }
}"""
STATUSES = {"SUCCESS", "FAILED", "CRASHED", "REMOVED", "BUILDING", "DEPLOYING", "WAITING",
            "NEEDS_APPROVAL", "QUEUED", "INITIALIZING", "SKIPPED", "SLEEPING", "REMOVING"}
GIB = Decimal(2**30)
MONTH_SECONDS = Decimal(30*24*3600)


@dataclass(frozen=True)
class Metric:
    values: tuple[Decimal | None, ...] = ()
    times: tuple[int, ...] = ()
    partial: bool = False
    state: str = "Недоступно"

    @property
    def single(self):
        return self.values[0] if len(self.values) == 1 else None

    @property
    def peak(self):
        return max((x for x in self.values if x is not None), default=None)


def parse_series(payload, unit, step):
    """Provider result, not arbitrary JSON. Missing is distinct from measured zero."""
    result = payload["railqlQuery"]
    timestamps = result["timestamps"]
    series = result["series"]
    if (result["unit"] != unit or type(result["stepSeconds"]) is not int
            or not isinstance(timestamps, list) or len(timestamps) > 2200
            or any(type(t) is not int or t < 0 or t > 4102444800 for t in timestamps)
            or timestamps != sorted(set(timestamps)) or not isinstance(series, list)
            or len(series) > 1 or (step == 0 and len(timestamps) != 1)):
        raise ValueError("Invalid metric shape")
    partial = bool(result["warnings"])
    if not series:
        return Metric(partial=partial, state="Нет измерений")
    row = series[0]
    if row["labels"] or len(row["values"]) != len(timestamps):
        raise ValueError("Unexpected grouping")
    values = []
    for value in row["values"]:
        if value is None:
            values.append(None)
        elif type(value) not in {int, float}:
            raise ValueError("Invalid value")
        else:
            v = Decimal(str(value))
            if not v.is_finite() or v < 0 or v > Decimal("1e22"):
                raise ValueError("Invalid value")
            values.append(v)
    state = "Частично / есть предупреждение" if partial or any(x is None for x in values) else "Измерено"
    if not any(x is not None for x in values):
        state = "Нет измерений"
    return Metric(tuple(values), tuple(timestamps), partial or any(x is None for x in values), state)


def iso(dt):
    return dt.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


def query_metric(token, environment, expression, period, unit, step=0):
    try:
        raw = _query(token, QUERY, {"environmentId": environment, "query": expression,
                     "startDate": iso(period.start_utc), "endDate": iso(period.end_utc), "stepSeconds": step})
        return parse_series(raw, unit, step)
    except (RailwayInspectError, ValueError, KeyError, TypeError, InvalidOperation):
        return Metric()


def specs(service):
    f = "{service=" + service
    return {
        "requests": (f"http{f}}} rollup count", "{requests}", 0),
        "errors": (f"http{f} http_status>=500}} rollup count", "{requests}", 0),
        "latency": (f"http{f}}} rollup histogram(total_duration) | p95", "ms", 0),
        "logs": (f"logs{f} level=error}} rollup count", "{logs}", 0),
        "cpu": (f"metric railway.cpu.time{f}}} | sum", "s", 0),
        "ram": (f"metric railway.memory.byte_seconds{f}}} | sum", "By.s", 0),
        "egress": (f"metric railway.network.tx{f}}} | sum", "By", 0),
        "memory_peak": (f"((metric railway.memory.usage{f}}}) / (metric railway.memory.limit{f}}})) | to % | max", "%", 300),
        "trend": (f"http{f}}} rollup count", "{requests}", 3600),
    }


def history(token, project, env, service, period):
    try:
        data = _query(token, DEPLOYMENTS, {"input": {"projectId": project, "environmentId": env,
                                                     "serviceId": service}, "first": 100})
        edges = data["deployments"]["edges"]
        if not isinstance(edges, list) or len(edges) > 100:
            raise ValueError("Invalid history")
        rows, seen = [], set()
        for edge in edges:
            row = edge["node"]
            identifier = row["id"]
            if identifier in seen:
                raise ValueError("Repeated deployment")
            seen.add(identifier)
            stamp = datetime.fromisoformat(row["createdAt"])
            if stamp.tzinfo is None:
                raise ValueError("Missing timezone")
            when = stamp.astimezone(UTC).replace(tzinfo=None)
            if period.start_utc <= when < period.end_utc:
                rows.append((iso(when), row["status"] if row["status"] in STATUSES else "UNKNOWN"))
        return sorted(rows, reverse=True), "Последние до 100 записей; текущий статус каждой"
    except (RailwayInspectError, ValueError, KeyError, TypeError, AttributeError):
        return [], "История недоступна"


def fetch(token, key, period):
    _, project, env, service = TARGETS[key]
    # Existing fixed, read-only membership verification; never query client BYOC bindings.
    inspect_binding(token, project, service, env)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {name: pool.submit(query_metric, token, env, expression, period, unit, step)
                for name, (expression, unit, step) in specs(service).items()}
        dep = pool.submit(history, token, project, env, service, period)
        return {name: job.result() for name, job in jobs.items()}, *dep.result()


def clean(value, digits="0.01"):
    return value.quantize(Decimal(digits)) if value is not None else None


def report(period: Period, key, metrics, deployments, history_state):
    def measured(name):
        m = metrics[name]
        return m.single if not m.partial else None

    def value(name):
        return metrics[name].single

    req, err = measured("requests"), measured("errors")
    rate = clean(err / req * 100) if req and err is not None and err <= req else None
    cpu, ram, egress = (measured(k) for k in ("cpu", "ram", "egress"))
    costs = (clean(cpu * 20 / MONTH_SECONDS, "0.0001") if cpu is not None else None,
             clean(ram * 10 / (GIB * MONTH_SECONDS), "0.0001") if ram is not None else None,
             clean(egress * Decimal("0.05") / GIB, "0.0001") if egress is not None else None)
    subtotal = sum(costs) if all(x is not None for x in costs) else None
    names = (("requests", "HTTP-запросы", "шт."), ("errors", "HTTP 5xx", "шт."),
             ("latency", "p95 задержки HTTP", "мс"), ("logs", "Строки журнала error", "шт."))
    rows = tuple((label, clean(value(code)), unit, metrics[code].state) for code, label, unit in names)
    rows += (("Доля 5xx", rate, "%", "Измерено" if rate is not None else "Не определена"),
             ("Максимум 5-мин. загрузки памяти реплики", clean(metrics["memory_peak"].peak), "%", metrics["memory_peak"].state))
    basis = f"{TARGETS[key][0]} · UTC {iso(period.start_utc)} — {iso(period.end_utc)}. "
    trend = metrics["trend"]
    timeline = tuple((datetime.fromtimestamp(t, UTC).isoformat(), clean(v))
                     for t, v in zip(trend.times, trend.values, strict=True))
    tables = [
        Table("technical", "Нагрузка и качество", "Railway RailQL", basis +
              "HTTP — только публичный edge; error строки не уникальные инциденты, p95 из распределения, не uptime.",
              ("Метрика", "Значение", "Единица", "Покрытие"), rows),
        Table("technical", "Ресурсы и ориентир стоимости", "RailQL + тарифы Railway (28.12.2026)",
              basis + "Только CPU, RAM, public egress по опубликованным тарифам контейнеров; не счёт, без диска, бэкапов, налогов, скидок, подписки и иных услуг.",
              ("Ресурс", "Измерено", "Единица", "Ориентир USD", "Покрытие"),
              (("CPU", clean(value("cpu") / 3600) if value("cpu") is not None else None, "vCPU·ч", costs[0], metrics["cpu"].state),
               ("RAM", clean(value("ram") / GIB / 3600) if value("ram") is not None else None, "GiB·ч", costs[1], metrics["ram"].state),
               ("Исходящий трафик", clean(value("egress") / GIB) if value("egress") is not None else None, "GiB", costs[2], metrics["egress"].state),
               ("Ориентир трёх компонентов", None, "", subtotal, "Не счёт" if subtotal is not None else "Неполные измерения"))),
        Table("technical", "Почасовая нагрузка HTTP", "RailQL", basis + trend.state,
              ("Начало интервала UTC", "Запросы"), timeline),
        Table("technical", "История релизов", "Railway deployments", basis + history_state +
              ". REMOVED не означает неуспех. Не DORA и не полная история состояний.",
              ("Создано UTC", "Текущий статус"), tuple(deployments)),
    ]
    actions = []
    if rate is not None and err and rate >= 1:
        actions.append(("Высокая доля ошибок 5xx", f"{err} из {req}; {rate}%.", "Проверить релиз, код ответа и зависимости в Observability."))
    elif err:
        actions.append(("Обнаружены ответы 5xx", f"{err} запросов.", "Разберите ошибки; число ответов не равно числу инцидентов."))
    if measured("latency") is not None and measured("latency") > 1000:
        actions.append(("p95 выше рабочего ориентира 1 с", f"{clean(value('latency'))} мс.",
                        "Найдите медленные маршруты; ориентир не договорный SLA."))
    peak = metrics["memory_peak"].peak
    if peak is not None and peak >= 80:
        actions.append(("Высокая загрузка памяти", f"До {clean(peak)}% за 5 минут.",
                        "Проверьте потребители памяти и лимиты; не увеличивайте тариф автоматически."))
    failures = sum(status in {"FAILED", "CRASHED"} for _, status in deployments)
    if failures:
        actions.append(("Релизы требуют разбора", f"{failures} записей FAILED/CRASHED.",
                        "Откройте историю и причину, исправьте перед повторной публикацией."))
    if req is None or not req:
        actions.append(("Нет подтверждённого покрытия HTTP", "Нет достаточного измерения запросов.",
                        "Для polling-ботов проверяйте доставку и heartbeat; отсутствие HTTP не означает простой."))
    if subtotal is None:
        actions.append(("Неполные данные затрат", "Не все три счётчика доступны.",
                        "Проверьте Usage Railway; не заменяйте пропуски нулями."))
    gaps = sum(m.state != "Измерено" for m in metrics.values())
    if gaps:
        actions.append(("Пробелы телеметрии", f"{gaps} источников не полностью измерены.",
                        "Не интерпретируйте отсутствие данных как ноль или здоровый сервис."))
    if not actions:
        actions.append(("Проверить рабочий контур", "По этим правилам критических признаков нет.", "Проверьте бизнес-метрики отдельно."))
    tables.insert(0, Table("technical", "Решения по эксплуатации", "Измерения и фиксированные ориентиры",
                           basis + "Факт → действие; не автоматическое изменение инфраструктуры.",
                           ("Что проверить", "Факт", "Действие"), tuple(actions)))
    return tables
