"""Small, non-HTML formatting vocabulary for authored material."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from markupsafe import Markup, escape

_TOKEN = re.compile(r"\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\([^\s)]+\)")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^\s)]+)\)")


def _safe_link(url: str) -> bool:
    if len(url) > 500 or any(ord(char) < 33 for char in url):
        return False
    try:
        parsed = urlsplit(url)
        return bool(
            parsed.scheme == "https" and parsed.hostname
            and not parsed.username and not parsed.password
            and parsed.port in (None, 443) and "\\" not in url
        )
    except ValueError:
        return False


def _inline(text: str) -> Markup:
    result = []
    cursor = 0
    for match in _TOKEN.finditer(text):
        result.append(escape(text[cursor:match.start()]))
        token = match.group()
        if token.startswith("**"):
            result.append(Markup("<strong>") + escape(token[2:-2]) + Markup("</strong>"))
        elif token.startswith("*"):
            result.append(Markup("<em>") + escape(token[1:-1]) + Markup("</em>"))
        else:
            link = _LINK.fullmatch(token)
            if link and _safe_link(link[2]):
                result.append(
                    Markup('<a href="{}" rel="noopener noreferrer" target="_blank">{}</a>')
                    .format(link[2], link[1])
                )
            else:
                result.append(escape(token))
        cursor = match.end()
    result.append(escape(text[cursor:]))
    return Markup("").join(result)


def format_body(text: str) -> Markup:
    """Only escaped text and the tags constructed below can reach Jinja."""
    rendered: list[Markup] = []
    kind = ""
    lines: list[str] = []

    def flush():
        if not lines:
            return
        if kind in ("ul", "ol"):
            rendered.append(
                Markup("<{}>").format(kind)
                + Markup("").join(Markup("<li>") + _inline(line) + Markup("</li>") for line in lines)
                + Markup("</{}>").format(kind)
            )
        else:
            tag = "blockquote" if kind == "quote" else "p"
            rendered.append(Markup("<{}>").format(tag) + Markup("<br>").join(map(_inline, lines))
                            + Markup("</{}>").format(tag))
        lines.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            kind = ""
            continue
        numbered = re.match(r"^\d{1,2}\.\s+(.+)$", line)
        if line.startswith(("- ", "* ")):
            next_kind, value = "ul", line[2:]
        elif numbered:
            next_kind, value = "ol", numbered[1]
        elif line.startswith("> "):
            next_kind, value = "quote", line[2:]
        else:
            next_kind, value = "p", line
        if next_kind != kind:
            flush()
            kind = next_kind
        lines.append(value)
    flush()
    return Markup("").join(rendered)
