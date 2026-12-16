"""Explicit working days for one project; no inferred public holidays."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

_DAY = timedelta(days=1)


@dataclass(frozen=True)
class WorkingCalendar:
    closed: tuple[date, ...] = ()
    extra: tuple[date, ...] = ()
    _off: tuple[date, ...] = field(init=False, repr=False)
    _on: tuple[date, ...] = field(init=False, repr=False)
    _exceptions: dict[date, bool] = field(init=False, repr=False)

    def __post_init__(self):
        if set(self.closed) & set(self.extra):
            raise ValueError("Дата не может быть рабочей и выходной одновременно")
        object.__setattr__(self, "_off", tuple(sorted({d for d in self.closed if d.weekday() < 5})))
        object.__setattr__(self, "_on", tuple(sorted({d for d in self.extra if d.weekday() >= 5})))
        object.__setattr__(self, "_exceptions", dict.fromkeys(self.closed, False) | dict.fromkeys(self.extra, True))

    def is_open(self, day: date) -> bool:
        return self._exceptions.get(day, day.weekday() < 5)

    def next_open(self, day: date) -> date:
        while not self.is_open(day):
            day += _DAY
        return day

    def count(self, start: date, finish: date) -> int:
        if finish < start:
            return 0
        weeks, rest = divmod((finish - start).days + 1, 7)
        weekdays = weeks * 5 + sum((start.weekday() + i) % 7 < 5 for i in range(rest))
        return (weekdays - (bisect_right(self._off, finish) - bisect_left(self._off, start))
                + (bisect_right(self._on, finish) - bisect_left(self._on, start)))

    def shift(self, day: date, steps: int) -> date:
        """Offset an open date by working days; logarithmic in the calendar span."""
        if not self.is_open(day):
            raise ValueError("Смещение начинается в рабочий день")
        if not steps:
            return day
        if not self._on and not self._off:
            weeks, rest = divmod(day.weekday() + steps, 5)
            return day + timedelta(days=weeks * 7 + rest - day.weekday())
        direction = 1 if steps > 0 else -1
        required = abs(steps) + 1
        low, high = 0, 2 * (abs(steps) + len(self._off)) + 14
        high = min(high, (date.max - day).days if direction == 1 else (day - date.min).days)
        while low <= high:
            middle = (low + high) // 2
            candidate = day + timedelta(days=direction * middle)
            count = self.count(day, candidate) if direction == 1 else self.count(candidate, day)
            if count < required:
                low = middle + 1
            else:
                high = middle - 1
        try:
            result = day + timedelta(days=direction * low)
        except OverflowError:
            raise OverflowError("Расчёт выходит за календарь") from None
        return result


def parse_exceptions(raw: str) -> tuple[date, ...]:
    """Accept a bounded list of ISO dates from a multiline mobile-friendly field."""
    tokens = raw.replace(",", " ").replace(";", " ").split()
    if len(tokens) > 180:
        raise ValueError("Не более 180 дат в одном списке")
    try:
        days = [date.fromisoformat(token) for token in tokens]
        if any(day.isoformat() != token or not 2000 <= day.year <= 2200
               for day, token in zip(days, tokens, strict=True)):
            raise ValueError
    except ValueError:
        raise ValueError("Введите даты в формате ГГГГ-ММ-ДД (2000–2200)") from None
    return tuple(sorted(set(days)))
