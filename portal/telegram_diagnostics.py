"""Operator-only, non-sending checks for the configured Studio notifier."""

import json
import os
import re
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

_TELEGRAM_HOST = "api.telegram.org"
_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}")
_PRIVATE_CHAT = re.compile(r"[1-9][0-9]{0,18}")
_USERNAME = re.compile(r"[A-Za-z0-9_]{1,32}")


def _telegram_read(
    token: str, method: str, fields: dict[str, str],
) -> tuple[int, dict]:
    """Do not follow redirects or log credential-bearing URLs or responses."""
    connection = HTTPSConnection(_TELEGRAM_HOST, timeout=3)
    try:
        connection.request(
            "POST", f"/bot{token}/{method}", urlencode(fields),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        response = connection.getresponse()
        try:
            payload = json.loads(response.read(32_769))
        except ValueError:
            payload = None
        return response.status, payload if isinstance(payload, dict) else {}
    finally:
        connection.close()


def check_studio_telegram() -> str:
    token = os.getenv("OMNI_STUDIO_BOT_TOKEN", "").strip()
    chat_id = os.getenv("OMNI_STUDIO_CHAT_ID", "").strip()
    if not token:
        return "Токен бота не настроен."
    if not _TOKEN.fullmatch(token):
        return "Формат токена неверный. Проверьте значение в Railway, не отправляя токен в чат."
    if not _PRIVATE_CHAT.fullmatch(chat_id):
        return "Не указан числовой ID личного чата Telegram."

    try:
        code, body = _telegram_read(token, "getMe", {})
        if code in (401, 404):
            return "Telegram не принял токен бота. Проверьте токен в BotFather и Railway."
        bot = body.get("result")
        if code != 200 or body.get("ok") is not True or not isinstance(bot, dict):
            return "Telegram не подтвердил проверку токена. Попробуйте проверку позже."
        username = bot.get("username")
        if not isinstance(username, str) or not _USERNAME.fullmatch(username):
            return "Telegram не вернул имя бота."
        code, body = _telegram_read(token, "getChat", {"chat_id": chat_id})
    except (OSError, HTTPException):
        return "Не удалось связаться с Telegram. Попробуйте проверку позже."

    if code in (400, 403):
        return (
            f"Токен принадлежит @{username}, но Telegram не подтвердил личный чат. "
            "Проверьте Telegram ID, отправьте /start этому боту и убедитесь, что он не заблокирован."
        )
    chat = body.get("result")
    if code != 200 or body.get("ok") is not True or not isinstance(chat, dict):
        return f"Токен принадлежит @{username}. Проверка личного чата не завершилась."
    if chat.get("type") != "private" or str(chat.get("id")) != chat_id:
        return f"Токен принадлежит @{username}, но ответ не совпал с указанным личным чатом."
    return f"Telegram подтвердил токен @{username} и личный чат. Сообщение не отправлялось."
