from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from conftest import assert_envelope

MAIL_KEY = "mail-key-with-at-least-32-characters-0123"
ANALYSIS = "0b5e7d4a-8f2b-4c1e-9a7d-3f6b2c1d0e9f"


def sign_in(client: TestClient) -> TestClient:
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def places(widgets: list[dict[str, Any]]) -> dict[str, tuple[int, int, int, int]]:
    return {w["id"]: (w["x"], w["y"], w["w"], w["h"]) for w in widgets}


def widget(**fields: Any) -> dict[str, Any]:
    return {"id": "w", "type": "note", "x": 0, "y": 0, "w": 4, "h": 2} | fields


def test_default_without_mail(signed_in: TestClient) -> None:
    body = signed_in.get("/api/v1/me/dashboard").json()
    assert body["customized"] is False
    kinds = [w["type"] for w in body["widgets"]]
    assert kinds == ["services", "recent", "analyses", "note"]
    assert places(body["widgets"])["recent"] == (8, 0, 4, 8)


def test_default_with_mail(make_client: Callable[..., TestClient]) -> None:
    client = sign_in(make_client(mail_credentials_key=MAIL_KEY))
    widgets = client.get("/api/v1/me/dashboard").json()["widgets"]
    mail = next(w for w in widgets if w["type"] == "mail")
    assert mail == {
        "id": "mail",
        "type": "mail",
        "x": 8,
        "y": 0,
        "w": 4,
        "h": 4,
        "title": "",
        "account_id": None,
        "folder_id": None,
        "unread_only": False,
        "limit": 6,
    }


def test_save_read_and_reset(signed_in: TestClient) -> None:
    layout = {
        "widgets": [
            widget(id="a", type="analysis", w=6, h=4, analysis_id=ANALYSIS),
            widget(id="n", x=6, w=6, h=2, text="Angebot Weber"),
            widget(id="r", type="recent", x=6, y=5, w=3, h=3, limit=10),
        ]
    }
    saved = signed_in.put("/api/v1/me/dashboard", json=layout)
    assert saved.status_code == 200
    assert saved.json()["customized"] is True
    body = signed_in.get("/api/v1/me/dashboard").json()
    assert body["customized"] is True
    # Gaps stay where the person left them.
    assert places(body["widgets"]) == {"a": (0, 0, 6, 4), "n": (6, 0, 6, 2), "r": (6, 5, 3, 3)}
    assert body["widgets"][1]["text"] == "Angebot Weber"
    assert body["widgets"][2]["limit"] == 10

    reset = signed_in.delete("/api/v1/me/dashboard")
    assert reset.status_code == 200
    assert reset.json()["customized"] is False
    assert signed_in.get("/api/v1/me/dashboard").json()["customized"] is False


def test_empty_start_page_is_allowed(signed_in: TestClient) -> None:
    assert signed_in.put("/api/v1/me/dashboard", json={"widgets": []}).status_code == 200
    assert signed_in.get("/api/v1/me/dashboard").json() == {"widgets": [], "customized": True}


def test_invalid_layouts_are_refused(signed_in: TestClient) -> None:
    refused = [
        [widget(type="clock")],
        [widget(x=10, w=4)],
        [widget(w=0)],
        [widget(h=17)],
        [widget(y=399, h=2)],
        [widget(unknown=1)],
        [widget(text="x" * 4001)],
        [widget(title="x" * 81)],
        [widget(id="has space")],
        [widget(type="analysis", analysis_id="../../etc")],
        [widget(type="mail", folder_id="a/b")],
        [widget(type="recent", limit=50)],
        # Same id twice, and two widgets on the same cells.
        [widget(), widget(x=6)],
        [widget(id="a"), widget(id="b", x=3, y=1)],
        [widget(id=f"w{i}", y=i * 2) for i in range(25)],
    ]
    for widgets in refused:
        response = signed_in.put("/api/v1/me/dashboard", json={"widgets": widgets})
        assert response.status_code == 422, widgets
    assert signed_in.put("/api/v1/me/dashboard", json={}).status_code == 422
    assert signed_in.get("/api/v1/me/dashboard").json()["customized"] is False


def test_changes_need_the_csrf_token(signed_in: TestClient) -> None:
    signed_in.headers.pop("X-CSRF-Token")
    response = signed_in.put("/api/v1/me/dashboard", json={"widgets": []})
    assert_envelope(response, "WORK-AUTH-001", 409)
    assert_envelope(signed_in.delete("/api/v1/me/dashboard"), "WORK-AUTH-001", 409)


def test_each_person_has_their_own(
    signed_in: TestClient, make_client: Callable[..., TestClient]
) -> None:
    signed_in.put("/api/v1/me/dashboard", json={"widgets": [widget(text="meins")]})
    other = sign_in(make_client(dev_user_sub="someone-else"))
    assert other.get("/api/v1/me/dashboard").json()["customized"] is False
    other.delete("/api/v1/me/dashboard")
    assert signed_in.get("/api/v1/me/dashboard").json()["widgets"][0]["text"] == "meins"


def test_export_contains_the_start_page(signed_in: TestClient) -> None:
    assert signed_in.get("/api/v1/me/export").json()["dashboard"] is None
    signed_in.put("/api/v1/me/dashboard", json={"widgets": [widget(text="Notiz")]})
    exported = signed_in.get("/api/v1/me/export").json()["dashboard"]
    assert exported["widgets"][0]["text"] == "Notiz"


def test_stored_layout_that_no_longer_validates_falls_back(signed_in: TestClient) -> None:
    signed_in.put("/api/v1/me/dashboard", json={"widgets": [widget()]})
    state = signed_in.app.state.work  # type: ignore[attr-defined]

    async def corrupt() -> None:
        from work_bff.db import DashboardLayout

        async with state.db.sessionmaker() as db, db.begin():
            row = await db.get(DashboardLayout, "dev-user")
            row.data = {"version": 1, "widgets": [{"id": "w", "type": "gone"}]}

    signed_in.portal.call(corrupt)  # type: ignore[union-attr]
    body = signed_in.get("/api/v1/me/dashboard").json()
    assert body["customized"] is False
    assert body["widgets"][0]["type"] == "services"
