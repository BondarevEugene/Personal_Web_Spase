"""Portable, entirely local browser preview for a saved Graph Studio scenario."""

from secrets import token_urlsafe

from fastapi import Request

from api.simple_builder import Scenario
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
