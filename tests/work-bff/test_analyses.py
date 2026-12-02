from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, assert_envelope, read_events

CSV = ("Region;Quartal;Umsatz\nNord;Q2;1.200,50\nNord;Q3;1.500\nSüd;Q2;900\nSüd;Q3;800\n").encode()


def upload(client: TestClient, data: bytes = CSV, name: str = "umsatz_2026.csv") -> Any:
    return client.post(
        "/api/v1/analyses",
        params={"filename": name},
        content=data,
        headers={"Content-Type": "text/csv"},
    )


def test_upload_creates_analysis_with_default_view(signed_in: TestClient) -> None:
    response = upload(signed_in)
    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "umsatz 2026"
    assert (body["row_count"], body["column_count"]) == (4, 3)
    assert body["source_info"]["delimiter"] == ";"
    assert body["view"]["x"] == "Region"
    assert body["result"]["categories"] == ["Nord", "Süd"]
    assert body["result"]["totals"] == [2700.5, 1700.0]

    listed = signed_in.get("/api/v1/analyses").json()["items"]
    assert [a["id"] for a in listed] == [body["id"]]
    # The analysis conversation is not a conversation of its own in the list.
    assert signed_in.get("/api/v1/conversations").json()["items"] == []


def test_upload_needs_csrf_and_refuses_bad_files(signed_in: TestClient, make_client: Any) -> None:
    token = signed_in.headers.pop("X-CSRF-Token")
    assert_envelope(upload(signed_in), "WORK-AUTH-001", 409)
    signed_in.headers["X-CSRF-Token"] = token
    assert_envelope(upload(signed_in, b"\xd0\xcf\x11\xe0xls"), "WORK-ANALYSIS-002", 422)
    assert_envelope(upload(signed_in, b""), "WORK-ANALYSIS-003", 422)

    small = make_client(analysis_max_bytes=10)
    small.get("/auth/login")
    small.headers["X-CSRF-Token"] = small.get("/api/v1/me").json()["csrf_token"]
    assert_envelope(upload(small), "WORK-ANALYSIS-001", 422)


def test_view_change_rows_and_export(signed_in: TestClient) -> None:
    aid = upload(signed_in).json()["id"]
    patched = signed_in.patch(
        f"/api/v1/analyses/{aid}",
        json={
            "title": "Umsatz",
            "view": {
                "chart": "table",
                "x": "Region",
                "measure": "Umsatz",
                "agg": "sum",
                "series": "Quartal",
                "filters": [{"column": "Region", "values": ["Nord"]}],
            },
        },
    ).json()
    assert patched["title"] == "Umsatz"
    assert patched["result"]["series"] == ["Q2", "Q3"]
    assert patched["result"]["values"] == [[1200.5, 1500.0]]

    rows = signed_in.get(f"/api/v1/analyses/{aid}/rows", params={"sort": "Umsatz"}).json()
    assert rows["total"] == 2
    assert [r[2] for r in rows["rows"]] == [1200.5, 1500]

    export = signed_in.get(f"/api/v1/analyses/{aid}/export.csv", params={"scope": "view"})
    assert export.headers["content-disposition"].startswith('attachment; filename="Umsatz-ansicht-')
    assert export.text.lstrip("﻿").splitlines() == ["Region;Q2;Q3;Gesamt", "Nord;1200,5;1500;2700,5"]
    raw = signed_in.get(
        f"/api/v1/analyses/{aid}/export.csv", params={"scope": "rows", "locale": "en"}
    )
    assert raw.text.lstrip("﻿").splitlines()[1] == "Nord,Q2,1200.5"
    # The page header's links carry no locale: the person's language decides.
    english = signed_in.get(
        f"/api/v1/analyses/{aid}/export.csv",
        params={"scope": "view"},
        headers={"Accept-Language": "en-GB,en;q=0.9"},
    )
    assert english.headers["content-disposition"].startswith('attachment; filename="Umsatz-view-')
    assert english.text.lstrip("﻿").splitlines()[1] == "Nord,1200.5,1500,2700.5"


def test_shares_keep_their_format_in_api_and_export(signed_in: TestClient) -> None:
    data = "Region;Marge\nNord;51,2 %\nSüd;48,8 %\n".encode()
    body = upload(signed_in, data, "marge.csv").json()
    assert [c["format"] for c in body["columns"]] == [None, "percent"]
    assert (body["view"]["measure"], body["view"]["agg"]) == ("Marge", "avg")
    aid = body["id"]
    view = signed_in.get(f"/api/v1/analyses/{aid}/export.csv", params={"scope": "view"})
    assert view.text.lstrip("﻿").splitlines() == ["Region;Marge", "Nord;51,2%", "Süd;48,8%"]
    rows = signed_in.get(
        f"/api/v1/analyses/{aid}/export.csv", params={"scope": "rows", "locale": "en"}
    )
    assert rows.text.lstrip("﻿").splitlines()[1:] == ["Nord,51.2%", "Süd,48.8%"]


def test_question_sends_the_analysis_to_the_model(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    analysis = upload(signed_in).json()
    preview = signed_in.get(f"/api/v1/analyses/{analysis['id']}/model-context").json()
    assert preview["rows_sent"] == preview["rows_total"] == 4

    response = signed_in.post(
        f"/api/v1/conversations/{analysis['conversation_id']}/messages",
        json={"content": "Welche Region liegt vorn?", "locale": "de"},
    )
    assert [name for name, _ in read_events(response)][-1] == "turn.finished"
    system = fake_llm.requests[-1]["messages"][0]
    assert system["role"] == "system"
    assert preview["text"] in system["content"]
    assert "Nord;Q2;1200.5" in system["content"]


def test_delete_analysis_removes_its_conversation(signed_in: TestClient) -> None:
    analysis = upload(signed_in).json()
    other = upload(signed_in).json()
    assert signed_in.delete(f"/api/v1/analyses/{analysis['id']}").status_code == 204
    assert signed_in.get(f"/api/v1/analyses/{analysis['id']}").status_code == 404
    assert signed_in.get(f"/api/v1/conversations/{analysis['conversation_id']}").status_code == 404
    assert signed_in.delete("/api/v1/analyses").json() == {"deleted": 1}
    assert signed_in.get(f"/api/v1/analyses/{other['id']}").status_code == 404


def test_analyses_are_private(signed_in: TestClient, make_client: Any) -> None:
    aid = upload(signed_in).json()["id"]
    stranger = make_client(dev_user_sub="someone-else")
    stranger.get("/auth/login")
    assert stranger.get(f"/api/v1/analyses/{aid}").status_code == 404
    assert stranger.get("/api/v1/analyses").json()["items"] == []
