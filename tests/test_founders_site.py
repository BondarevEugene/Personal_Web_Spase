"""Founders presentation contract: routes, portraits and reviewed captions."""
from fastapi.testclient import TestClient
from server import app


def test_founders_on_homepage():
    with TestClient(app) as client:
        page=client.get("/")
        assert page.status_code==200
        html=page.text
        assert 'id="founders"' in html
        assert 'id="founders-heading"' in html
        assert '/studio-assets/founders/founder-01.webp' in html
        assert '/studio-assets/founders/founder-02.webp' in html
        assert 'home_page.bundle.css?v=4' in html
        assert 'href="#founders"' in html
        assert html.count('class="omni-founder-card"') == 2


def test_founders_styles_are_scoped():
    with TestClient(app) as client:
        r=client.get("/studio-assets/founders.css")
        assert r.status_code==200
        assert ".omni-founders-grid" in r.text
        assert "@media(max-width:540px)" in r.text


def test_approved_caption_is_under_each_portrait():
    with TestClient(app) as client:
        html = client.get("/").text
        cards = html.split('class="omni-founder-card"')[1:]
        expected = (
            ("founder-01.webp", "Евгений Бондарев", "разработчик и системный архитектор"),
            ("founder-02.webp", "Ольга Волощенко", "Директор по развитию"),
        )
        for card, (asset, name, role) in zip(cards, expected, strict=True):
            portrait, caption = card.split("<figcaption>", 1)
            caption = caption.split("</figcaption>", 1)[0]
            assert asset in portrait
            assert f"<strong>{name}</strong>" in caption
            assert role in caption and "<p>" in caption
            assert client.get(f"/studio-assets/founders/{asset}").status_code == 200
        assert html.count("Теперь посмотрим, что можно сделать ещё лучше.") == 1


def test_company_mission_and_goal_are_visible_with_the_team():
    with TestClient(app) as client:
        html = client.get("/").text
        section = html.split('id="founders"', 1)[1].split("</section>", 1)[0]
        assert "<dt>Миссия</dt>" in section and "<dt>Цель</dt>" in section
        assert "Вернуть людям время на работу, где нужен человек." in section
        assert "Чтобы ни одна заявка не застревала между чатами и таблицами." in section
