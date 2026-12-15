"""Allowlisted navigation state for opening a card from Growth attention."""

from collections.abc import Mapping
from urllib.parse import urlencode

ATTENTION_FILTERS = {
    "all": "Все", "deadline": "Сроки", "step": "Следующие шаги",
    "new": "Ждут разбора", "unplanned": "Без плана",
}


def attention_context(query: Mapping[str, str]) -> dict[str, str]:
    """Keep only a known filter and a bounded page number, never an arbitrary URL."""
    kind = query.get("return_kind", "")
    if kind not in ATTENTION_FILTERS:
        return {}
    context = {"return_kind": kind}
    page = query.get("return_page", "")
    if len(page) <= 6 and page.isascii() and page.isdecimal() and 1 < int(page) <= 100000:
        context["return_page"] = str(int(page))
    return context


def attention_return_url(context: Mapping[str, str]) -> str:
    if not context:
        return ""
    params = {"kind": context["return_kind"]}
    if "return_page" in context:
        params["page"] = context["return_page"]
    return "/support/growth/attention?" + urlencode(params)
