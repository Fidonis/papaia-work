from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, read_events


def test_defaults_come_with_me(signed_in: TestClient) -> None:
    me = signed_in.get("/api/v1/me").json()
    assert me["settings"] == {
        "locale": "auto",
        "theme": "system",
        "default_model": None,
        "send_on_enter": True,
        "show_reasoning": False,
        "notes_enabled": True,
        "about_me": "",
        "answer_style": "",
    }
    assert me["me_url"] is None


def test_me_link_when_configured(make_client: Any) -> None:
    client = make_client(me_url="https://me.example.org")
    client.get("/auth/login")
    assert client.get("/api/v1/me").json()["me_url"] == "https://me.example.org"


def test_patch_keeps_other_settings(signed_in: TestClient) -> None:
    first = signed_in.patch("/api/v1/me/settings", json={"locale": "en", "theme": "dark"})
    assert first.status_code == 200
    second = signed_in.patch("/api/v1/me/settings", json={"send_on_enter": False}).json()
    assert (second["locale"], second["theme"], second["send_on_enter"]) == ("en", "dark", False)
    assert signed_in.get("/api/v1/me/settings").json() == second


def test_invalid_settings_are_refused(signed_in: TestClient) -> None:
    assert signed_in.patch("/api/v1/me/settings", json={"locale": "fr"}).status_code == 422
    assert signed_in.patch("/api/v1/me/settings", json={"about_me": "x" * 2001}).status_code == 422
    assert signed_in.patch("/api/v1/me/settings", json={"unknown": 1}).status_code == 422
    nulled = signed_in.patch("/api/v1/me/settings", json={"send_on_enter": None})
    assert (nulled.status_code, nulled.json()["detail"]) == (422, "invalid_settings")
    model = signed_in.patch("/api/v1/me/settings", json={"default_model": "not-offered"})
    assert (model.status_code, model.json()["detail"]) == (422, "model_not_allowed")


def test_default_model_and_notes_reach_the_model(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    signed_in.patch(
        "/api/v1/me/settings",
        json={
            "default_model": "chat-small",
            "about_me": "Ich arbeite im Einkauf.",
            "answer_style": "Kurz, in Stichpunkten.",
        },
    )
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo", "locale": "de"}
    )
    started = dict(read_events(response))["turn.started"]
    assert started["model"] == "chat-small"
    request = fake_llm.requests[-1]
    assert request["model"] == "chat-small"
    system = request["messages"][0]["content"]
    assert "Ich arbeite im Einkauf." in system
    assert "Kurz, in Stichpunkten." in system

    signed_in.patch("/api/v1/me/settings", json={"notes_enabled": False, "default_model": None})
    signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Und?"})
    assert "Einkauf" not in fake_llm.requests[-1]["messages"][0]["content"]
    # The conversation keeps the model it started with.
    assert fake_llm.requests[-1]["model"] == "chat-small"


def test_export_and_delete_all_conversations(signed_in: TestClient) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})
    analysis = signed_in.post(
        "/api/v1/analyses",
        params={"filename": "a.csv"},
        content=b"a;b\nx;1\n",
    ).json()

    export = signed_in.get("/api/v1/me/export")
    assert export.headers["content-disposition"].startswith(
        'attachment; filename="papaia-work-export-'
    )
    body = export.json()
    assert body["format"] == "papaia.work-export/1"
    titles = {c["id"]: c for c in body["conversations"]}
    assert titles[cid]["messages"][0]["content"] == "Hallo"
    assert titles[analysis["conversation_id"]]["analysis_id"] == analysis["id"]
    assert body["analyses"][0]["rows"] == [["x", 1]]

    assert signed_in.delete("/api/v1/conversations").json() == {"deleted": 1}
    assert signed_in.get(f"/api/v1/conversations/{cid}").status_code == 404
    # Analyses and their conversations stay.
    assert signed_in.get(f"/api/v1/analyses/{analysis['id']}").status_code == 200
