"""Regression guard for the decorative public footer, independent of DB and bots."""
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PAGES = (
    "index.html",
    "omni_site/templates/studio.html",
    "omni_site/templates/_public_footer.html",
)

def test_signature_preserves_public_footer_and_cms():
    for path in PAGES:
        source = (ROOT / path).read_text(encoding="utf-8")
        footer = source.split("<footer", 1)[1]
        if path == "index.html":
            assert source.count('rel="stylesheet"') == 1
            assert "home_page.bundle.css?v=6" in source
        else:
            version = 2 if path == "omni_site/templates/studio.html" else 1
            assert source.count(f"footer_machine.css?v={version}") == 1
        assert footer.count('class="omni-footer-machine"') == 1
        assert 'footer_machine.svg?v=1' in footer
        assert all(f"<li>{stage}</li>" in footer for stage in ("Идея", "Архитектура", "Код", "Продукт"))
        assert "GEN-OS" in footer
        assert "OMNI_FOOTER_DIRECTORY" in footer or "public_footer_directory()" in footer
    for path in PAGES[:2]:
        assert 'class="footer-hero omni-machine-hero"' in (ROOT / path).read_text(encoding="utf-8")

def test_assets_are_local_and_motion_limited():
    svg = (ROOT / "omni_site/static/footer_machine.svg").read_text(encoding="utf-8")
    ET.fromstring(svg)
    assert "@media(prefers-reduced-motion:reduce)" in svg
    assert "animation-iteration-count:1" in svg
    assert "animation-duration:4.6s" in svg
    assert "<script" not in svg and "foreignObject" not in svg
    stylesheet = (ROOT / "omni_site/static/footer_machine.css").read_text(encoding="utf-8")
    assert "@media (max-width: 920px)" in stylesheet
    assert "minmax(0, 1fr)" in stylesheet

def test_founder_colophon_under_studio_footer_wordmark():
    source = (ROOT / "omni_site/templates/studio.html").read_text(encoding="utf-8")
    footer = source.split("<footer", 1)[1]
    credit = '<small class="footer-founder-credit">Founded by <strong>Eugene Bondarev</strong></small>'
    assert footer.count(credit) == 1
    assert 'PYTHON ENGINEERING / STUDIO</small>' + credit in footer
    assert credit not in source.split("<footer", 1)[0]
    sheet = (ROOT / "omni_site/static/footer_machine.css").read_text(encoding="utf-8")
    assert ".footer-brand .brand-word .footer-founder-credit" in sheet
    assert "color: #a4d1bf" in sheet
