from __future__ import annotations

import json
from functools import partial

from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, assert_envelope, delta, read_events
from work_bff.state import AppState


def test_api_needs_a_session(client: TestClient) -> None:
    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/conversations").status_code == 401


def test_dev_login_and_me(signed_in: TestClient) -> None:
    me = signed_in.get("/api/v1/me").json()
    assert me["sub"] == "dev-user"
    assert me["partner_name"] == "papaia"
    assert "work-user" in me["roles"]


def test_login_keeps_only_local_next(client: TestClient) -> None:
    response = client.get("/auth/login?next=//evil.example/x", follow_redirects=False)
    assert response.headers["location"] == "/"
    response = client.get("/auth/login?next=/c/abc", follow_redirects=False)
    assert response.headers["location"] == "/c/abc"


def test_changes_need_the_csrf_token(signed_in: TestClient) -> None:
    token = signed_in.headers.pop("X-CSRF-Token")
    assert_envelope(signed_in.post("/api/v1/conversations", json={}), "WORK-AUTH-001", 409)
    signed_in.headers["X-CSRF-Token"] = "wrong"
    assert_envelope(signed_in.post("/api/v1/conversations", json={}), "WORK-AUTH-001", 409)
    signed_in.headers["X-CSRF-Token"] = token
    assert signed_in.post("/api/v1/conversations", json={}).status_code == 201


def test_models_without_embeddings(signed_in: TestClient) -> None:
    body = signed_in.get("/api/v1/models").json()
    assert body == {
        "models": ["chat-large", "chat-small"],
        "default": "chat-large",
        "names": {},
        "no_tools": [],
        "route_classes": {},
        "text_class": "internal",
        "mail_class": "professional_secret",
        "file_class": "professional_secret",
        "vision": [],
    }


def test_models_allowlist_and_default(make_client) -> None:  # type: ignore[no-untyped-def]
    client = make_client(models="chat-small,unknown", default_model="chat-small")
    client.get("/auth/login")
    assert client.get("/api/v1/models").json() == {
        "models": ["chat-small"],
        "default": "chat-small",
        "names": {},
        "no_tools": [],
        "route_classes": {},
        "text_class": "internal",
        "mail_class": "professional_secret",
        "file_class": "professional_secret",
        "vision": [],
    }


def test_conversation_crud(signed_in: TestClient) -> None:
    created = signed_in.post("/api/v1/conversations", json={}).json()
    cid = created["id"]
    assert created["title"] == ""

    patched = signed_in.patch(f"/api/v1/conversations/{cid}", json={"title": "Plan"}).json()
    assert patched["title"] == "Plan"
    items = signed_in.get("/api/v1/conversations").json()["items"]
    assert [c["id"] for c in items] == [cid]

    assert signed_in.delete(f"/api/v1/conversations/{cid}").status_code == 204
    assert signed_in.get(f"/api/v1/conversations/{cid}").status_code == 404
    assert signed_in.delete(f"/api/v1/conversations/{cid}").status_code == 404


def _session_for(client: TestClient, sub: str, roles: list[str]) -> str:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    create = partial(state.sessions.create, sub=sub, name=sub, email="", roles=roles, tokens=None)
    cookie: str = client.portal.call(create)  # type: ignore[union-attr]
    return cookie


def test_other_people_cannot_see_a_conversation(signed_in: TestClient) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    signed_in.cookies.set("work_session", _session_for(signed_in, "someone-else", ["work-user"]))
    assert signed_in.get(f"/api/v1/conversations/{cid}").status_code == 404
    assert signed_in.get("/api/v1/conversations").json()["items"] == []


def test_session_without_role_is_refused(signed_in: TestClient) -> None:
    signed_in.cookies.set("work_session", _session_for(signed_in, "guest", ["other"]))
    assert signed_in.get("/api/v1/me").status_code == 403


def test_message_streams_and_is_stored(signed_in: TestClient, fake_llm: FakeLiteLLM) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"content": "Wie lange müssen wir Eingangsrechnungen aufbewahren?"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response)
    names = [name for name, _ in events]
    assert names == [
        "turn.started",
        "conversation.updated",
        "text.delta",
        "text.delta",
        "text.done",
        "turn.finished",
    ]
    assert events[0][1]["model"] == "chat-large"
    assert events[1][1]["title"] == "Wie lange müssen wir Eingangsrechnungen aufbewahren?"
    assert events[4][1]["text"] == "Hallo, wie kann ich helfen?"
    assert events[5][1]["usage"] == {"prompt_tokens": 12, "completion_tokens": 7}

    sent = fake_llm.requests[0]
    assert sent["model"] == "chat-large"
    assert sent["stream"] is True
    assert sent["user"].startswith("work-") and "dev-user" not in sent["user"]
    assert sent["messages"][0]["role"] == "system"
    assert sent["messages"][-1]["content"].startswith("Wie lange")

    detail = signed_in.get(f"/api/v1/conversations/{cid}").json()
    assert detail["model"] == "chat-large"
    assert [(m["role"], m["status"]) for m in detail["messages"]] == [
        ("user", "complete"),
        ("assistant", "complete"),
    ]
    assert detail["messages"][1]["content"] == "Hallo, wie kann ich helfen?"


def test_reasoning_is_streamed_and_kept(signed_in: TestClient, fake_llm: FakeLiteLLM) -> None:
    fake_llm.answer = [delta(reasoning="Erst prüfen."), delta("Antwort."), "[DONE]"]
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    events = read_events(
        signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Frage"})
    )
    assert ("reasoning.delta", {"delta": "Erst prüfen."}) in events
    message = signed_in.get(f"/api/v1/conversations/{cid}").json()["messages"][1]
    assert message["reasoning"] == "Erst prüfen."
    assert message["content"] == "Antwort."


def test_model_failure_is_reported_and_stored(signed_in: TestClient, fake_llm: FakeLiteLLM) -> None:
    fake_llm.status = 500
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    events = read_events(
        signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})
    )
    assert events[-1][0] == "turn.failed"
    failed = events[-1][1]
    # The envelope's code and class; the model service's own words stay in the log.
    assert (failed["code"], failed["class"]) == ("WORK-CHAT-003", "upstream_unavailable")
    assert failed["correlation_id"]
    assert "detail" not in failed
    assert "upstream broke" not in json.dumps(events)
    messages = signed_in.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert messages[1]["status"] == "failed"
    assert (messages[1]["error"], messages[1]["error_class"]) == (
        "WORK-CHAT-003",
        "upstream_unavailable",
    )

    # A failed answer is not part of the next context.
    fake_llm.status = 200
    read_events(signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Und?"}))
    roles = [m["role"] for m in fake_llm.requests[-1]["messages"]]
    assert roles == ["system", "user", "user"]


def test_regenerate_replaces_the_last_answer(signed_in: TestClient, fake_llm: FakeLiteLLM) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    read_events(signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hi"}))
    fake_llm.answer = [delta("Zweite Fassung."), "[DONE]"]
    events = read_events(
        signed_in.post(f"/api/v1/conversations/{cid}/regenerate", json={"model": "chat-small"})
    )
    assert events[0][1]["user_message"] is None
    assert events[-1][0] == "turn.finished"
    messages = signed_in.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert [m["content"] for m in messages] == ["Hi", "Zweite Fassung."]
    assert messages[1]["model"] == "chat-small"
    assert fake_llm.requests[-1]["messages"][-1] == {"role": "user", "content": "Hi"}


def test_regenerate_without_messages(signed_in: TestClient) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.post(f"/api/v1/conversations/{cid}/regenerate", json={})
    assert response.status_code == 409


def test_unknown_model_is_refused(signed_in: TestClient) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": "x", "model": "embed"}
    )
    assert_envelope(response, "WORK-CHAT-001", 422)


def test_too_long_message(make_client) -> None:  # type: ignore[no-untyped-def]
    client = make_client(max_message_chars=10)
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "x" * 11})
    assert_envelope(response, "WORK-CHAT-005", 422)


def test_logout_ends_the_session(signed_in: TestClient) -> None:
    token = signed_in.headers["X-CSRF-Token"]
    response = signed_in.post("/auth/logout", data={"pk_csrf": token}, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/_kit/signed-out")
    assert signed_in.get("/api/v1/me").status_code == 401


def test_a_conversation_as_text(signed_in: TestClient) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    signed_in.patch(f"/api/v1/conversations/{cid}", json={"title": "Fragen zum Bericht"})
    sent = signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo?"})
    assert sent.status_code == 200
    response = signed_in.get(f"/api/v1/conversations/{cid}/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == (
        "attachment; filename=\"conversation.txt\"; filename*=UTF-8''Fragen%20zum%20Bericht.txt"
    )
    assert response.text == (
        "Fragen zum Bericht\n\nSie:\nHallo?\n\npapaia:\nHallo, wie kann ich helfen?\n"
    )
    english = signed_in.get(
        f"/api/v1/conversations/{cid}/export", headers={"Accept-Language": "en"}
    )
    assert "\nYou:\nHallo?\n" in english.text


def test_only_the_owner_exports_a_conversation(make_client) -> None:  # type: ignore[no-untyped-def]
    owner = make_client()
    owner.get("/auth/login")
    owner.headers["X-CSRF-Token"] = owner.get("/api/v1/me").json()["csrf_token"]
    cid = owner.post("/api/v1/conversations", json={}).json()["id"]
    other = make_client(dev_user_sub="someone-else")
    other.get("/auth/login")
    assert_envelope(other.get(f"/api/v1/conversations/{cid}/export"), "PK-ACCESS-001", 404)
    untitled = owner.get(f"/api/v1/conversations/{cid}/export")
    assert untitled.text == "Unbenanntes Gespräch\n"
