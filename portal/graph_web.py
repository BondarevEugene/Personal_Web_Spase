"""Portable, entirely local browser preview for a saved Graph Studio scenario."""

import io
import json
import zipfile
from pathlib import Path
from secrets import token_urlsafe

from fastapi import HTTPException, Request
from fastapi.responses import Response

from api.simple_builder import Scenario, release_preflight
from portal.routes import templates


def web_preview(request: Request, scenario: Scenario, revision: str, version: int, download: bool):
    nonce = token_urlsafe(24)
    policy = (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
        "connect-src 'none'; base-uri 'none'; form-action 'none'"
    )
    contract = scenario.model_dump(exclude={"nodes": {"__all__": {"media"}}})
    headers = {
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": policy + "; frame-ancestors 'none'; sandbox allow-scripts",
        "X-Omni-Project-Revision": revision,
    }
    if download:
        headers["Content-Disposition"] = f'attachment; filename="omnifactory-web-{revision[:12]}.html"'
    return templates.TemplateResponse(
        request=request, name="graph_web.html", headers=headers, context={
            "nonce": nonce, "policy": policy, "contract": contract,
            "revision": revision, "version": version,
        },
    )


WEB_START = """# OmniFactory: локальный веб-чат

1. Распакуйте ZIP в отдельную папку.
2. Выполните python app.py (Python 3.10+; пакеты не нужны).
3. Откройте http://127.0.0.1:8080. Если порт занят: python app.py --port 8081.
4. Для остановки нажмите Ctrl+C. При повторном запуске используйте тот же порт.

Чат работает только на самом компьютере. Не выставляйте его в интернет
через прокси, туннели или переадресацию. Это локальный пилот без
интеграций, входа клиентов, панели оператора и доставки в CRM/Telegram.

Используйте только вымышленные данные. Ответы хранятся в chat.sqlite3,
не передаются наружу и восстанавливаются после перезапуска в том же
браузере. «Начать заново» заменяет текущий диалог; просроченные сессии
удаляются при следующем запросе. После завершения пилота остановите
программу и удалите локальный файл базы, если он больше не нужен.

Медиа показывается заглушками. Лимит: 50 блоков на диалог, 300 символов
на ответ и на значение переменной. Пакет содержит данные сценария:
проверьте его содержимое перед передачей другому человеку.
"""


def web_server_export(scenario: Scenario, revision: str):
    review = release_preflight(scenario)
    if not review["ready"]:
        raise HTTPException(422, {
            "message": "Веб-чат не экспортирован: исправьте ошибки схемы.",
            "errors": [entry["message"] for entry in review["issues"] if entry["severity"] == "error"],
        })
    contract = {
        "schema": "omnifactory.web-chat.v1",
        "revision": revision,
        "scenario": scenario.model_dump(exclude={"nodes": {"__all__": {"media"}}}),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("app.py", Path(__file__).with_name("web_channel_runtime.py").read_bytes())
        bundle.writestr("scenario.json", json.dumps(contract, ensure_ascii=False, indent=2))
        bundle.writestr("README.md", WEB_START)
    return Response(output.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="omnifactory-web-chat-{revision[:12]}.zip"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "X-Omni-Project-Revision": revision,
    })
