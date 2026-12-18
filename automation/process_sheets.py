"""Fixed-destination Google Sheets adapter for explicitly approved pilot exports."""
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials
from requests import Session
from requests.exceptions import RequestException

TAB = "OmniPilot"
HEADERS = ["Ticket", "Mode", "Queue", "Created UTC"]
MAX_ROW = 1000
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://sheets.googleapis.com/v4/spreadsheets"


@dataclass(frozen=True)
class Target:
    spreadsheet: str
    service_email: str
    key: str = field(repr=False)

    @property
    def fingerprint(self):
        return hashlib.sha256(f"{self.spreadsheet}\n{TAB}\n{self.service_email}".encode()).hexdigest()


def configured_target(owner_id: str):
    if owner_id != os.getenv("OMNI_PROCESS_SHEETS_OWNER_ID", "").strip():
        return None
    spreadsheet = os.getenv("OMNI_PROCESS_SHEETS_SPREADSHEET_ID", "").strip()
    raw = os.getenv("OMNI_PROCESS_SHEETS_SERVICE_ACCOUNT_JSON", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,120}", spreadsheet) or not 0 < len(raw) <= 12_000:
        return None
    try:
        account = json.loads(raw)
        if not isinstance(account, dict) or account.get("type") != "service_account":
            return None
        email, key = account["client_email"], account["private_key"]
        if not isinstance(email, str) or not re.fullmatch(r"[\w.-]+@[\w.-]+\.gserviceaccount\.com", email):
            return None
        if not isinstance(key, str) or not key.startswith("-----BEGIN PRIVATE KEY-----"):
            return None
    except (ValueError, KeyError):
        return None
    return Target(spreadsheet, email, key)


class SheetsExportError(RuntimeError):
    """Only safe messages are propagated to the pilot trace."""


class _NoRedirectSession(Session):
    def request(self, method, url, **kwargs):
        if url != TOKEN_URL:
            raise ValueError("Unexpected token endpoint")
        return super().request(method, url, **{**kwargs, "allow_redirects": False, "timeout": 5})


def _access_token(target):
    creds = Credentials.from_service_account_info({
        "client_email": target.service_email, "private_key": target.key, "token_uri": TOKEN_URL,
    }, scopes=[SCOPE])
    with _NoRedirectSession() as session:
        session.trust_env = False
        creds.refresh(Request(session=session))
    if not creds.token:
        raise SheetsExportError("Google не выдал токен")
    return creds.token


def _request(client, method, url, **kwargs):
    with client.stream(method, url, **kwargs) as reply:
        if reply.status_code in {401, 403, 404}:
            raise SheetsExportError("Нет доступа к тестовой таблице Google Sheets")
        if reply.status_code >= 300:
            if reply.status_code == 400:
                raise SheetsExportError("Проверьте вкладку OmniPilot и её диапазон")
            raise SheetsExportError("Google Sheets временно не подтвердил операцию")
        body = bytearray()
        for chunk in reply.iter_bytes(chunk_size=4096):
            if len(body) + len(chunk) > 8192:
                raise SheetsExportError("Ответ Google Sheets слишком велик")
            body.extend(chunk)
    response = json.loads(body)
    if not isinstance(response, dict):
        raise SheetsExportError("Некорректный ответ Google Sheets")
    return response


def export_row(target: Target, row: int, values: list[str], *, transport=None):
    if not 2 <= row <= MAX_ROW or len(values) != len(HEADERS):
        raise SheetsExportError("Строка вне разрешённого тестового диапазона")
    base = f"{API}/{target.spreadsheet}/values/"
    address = f"{TAB}!A{row}:D{row}"
    try:
        with httpx.Client(
            timeout=5, follow_redirects=False, trust_env=False, transport=transport,
            headers={"Authorization": f"Bearer {_access_token(target)}"},
        ) as client:
            header = _request(client, "GET", base + quote(f"{TAB}!A1:D1", safe=""),
                              params={"valueRenderOption": "FORMULA"})
            if header.get("values") != [HEADERS]:
                raise SheetsExportError("Заголовки тестовой вкладки OmniPilot не совпадают")
            prior = _request(client, "GET", base + quote(address, safe=""),
                             params={"valueRenderOption": "FORMULA"}).get("values", [])
            if prior == [values]:
                return address
            if prior and any(cell for line in prior for cell in line):
                raise SheetsExportError("Строка занята: тестовые данные не перезаписаны")
            result = _request(client, "PUT", base + quote(address, safe=""),
                              params={"valueInputOption": "RAW"}, json={"range": address, "values": [values]})
            if result.get("updatedRows") != 1 or result.get("updatedColumns") != len(values):
                raise SheetsExportError("Google не подтвердил запись строки")
            return address
    except (httpx.HTTPError, GoogleAuthError, RequestException, TypeError, ValueError):
        raise SheetsExportError("Не удалось подтвердить запись в Google Sheets") from None
