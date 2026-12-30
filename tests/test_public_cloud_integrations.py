"""The deployment offer is public; operator resource state is never rendered here."""
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from omni_site.cloud_public import CLOUD_PLATFORMS
from server import app

PAGE = "/cloud-integrations"
CLIENT = TestClient(app)


def test_public_cloud_offer_has_five_distinct_flow_diagrams_and_official_docs():
    response = CLIENT.get(PAGE)
    assert response.status_code == 200
    assert "Ваше приложение." in response.text
    assert "Как проходит развёртывание" in response.text
    assert "возможную конфигурацию, а не текущие подключения" in response.text
    assert response.text.count('class="cloud-mini-flow"') == 5
    assert response.text.count('href="/studio#contact"') >= 2
    assert len({provider.key for provider in CLOUD_PLATFORMS}) == 5
    for provider in CLOUD_PLATFORMS:
        assert f'id="{provider.key}"' in response.text
        assert f'href="{provider.docs_url}"' in response.text
        assert urlsplit(provider.docs_url).hostname in {
            "docs.railway.com", "docs.cloud.google.com", "docs.aws.amazon.com",
            "learn.microsoft.com", "render.com",
        }
    # The global public footer intentionally links to the protected bot API docs.
    # All other admin links and operator resource data remain absent.
    assert "/admin/" not in response.text.replace('href="/admin/bots/api"', '')
    assert 'href="/admin/bots/api"' in response.text
    protected = CLIENT.get("/admin/bots/api", follow_redirects=False)
    assert protected.status_code in {401, 303}
    if protected.status_code == 303:
        assert protected.headers["location"] == "/account/login?next=/admin/bots/api"


def test_public_cloud_offer_is_discoverable_and_assets_resolve(monkeypatch):
    assert f'href="{PAGE}"' in CLIENT.get("/services").text
    assert f'href="{PAGE}"' in CLIENT.get("/sitemap").text
    css = CLIENT.get("/studio-assets/cloud-public.css")
    assert css.status_code == 200 and ".cloud-grid" in css.text and "max-width:365px" in css.text
    artwork = CLIENT.get("/studio-assets/cloud-topology.svg")
    assert artwork.status_code == 200 and "image/svg+xml" in artwork.headers["content-type"]
    assert ET.fromstring(artwork.content).tag.endswith("}svg")
    monkeypatch.setenv("OMNI_PUBLIC_BASE_URL", "https://omni.example.com")
    assert f"<loc>https://omni.example.com{PAGE}</loc>" in CLIENT.get("/sitemap.xml").text
    robots = CLIENT.get("/robots.txt").text
    assert f"Allow: {PAGE}$" in robots
    assert "Disallow: /cloud" in robots
