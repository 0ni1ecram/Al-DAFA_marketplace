from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("AL_DHAFRA_DB_PATH", str(tmp_path / "app.db"))
    at = AppTest.from_file(APP_PATH, default_timeout=60)
    at.run()
    assert not at.exception
    return at


def _nav(at):
    return next(r for r in at.radio if r.label == "Navigation")


def _persona(at):
    return next(s for s in at.selectbox if s.label == "Active User")


def test_every_view_renders_for_every_persona(app):
    for user_id in _persona(app).options:
        _persona(app).set_value(user_id).run()
        for view in _nav(app).options:
            _nav(app).set_value(view).run()
            assert not app.exception, (user_id, view, app.exception)


def test_add_to_cart_and_checkout(app):
    next(b for b in app.button if b.label == "Add to Cart").click().run()
    assert "🛒 Cart (1)" in _nav(app).options
    _nav(app).set_value("🛒 Cart").run()
    next(b for b in app.button if b.label.startswith("Pay ")).click().run()
    assert not app.exception
    assert any("Payment completed" in s.value for s in app.success)
    assert _nav(app).value == "🛒 Cart"
