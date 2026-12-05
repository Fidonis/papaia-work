"""The module panel and the dialog its delete action leads to, as work-bff and the front end write
them.

`tests/fixtures/panel-conversations.json` holds fixed conversations and a moment just after
midnight in Europe/Berlin. `panel-body.de.html` is the body of the panel work-bff writes for
them; the front end's rows for the same data must equal it
(tests/work-web/frame/ConversationPanel.test.tsx). `delete-dialog.de.html` is the kit's pattern 5
for one conversation, which the front end's page `/c/{id}/delete` renders
(tests/work-web/features/chat/ConversationPages.test.tsx).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from papaia_kit.ui.specimen import reference_environment

from work_bff.frame.panel import Row, panel
from work_bff.frame.shell import render, shell_input
from work_bff.frame.texts import frame_texts

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
# A form token of the fixtures, never one of a session.
TOKEN = "fixture-token-0001"
BODY_START = '<div class="pk-panel-body" data-pk-panel-body>'


def _data() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (FIXTURES / "panel-conversations.json").read_text(encoding="utf-8")
    )
    return data


def _body(document: str) -> str:
    """The children of the panel's body; it holds no `div` of its own."""
    return document.split(BODY_START, 1)[1].split("</div>", 1)[0].strip()


def panel_body(data: dict[str, Any]) -> str:
    """The body of the panel work-bff writes for the fixture's conversations."""
    zone = ZoneInfo(data["time_zone"])
    rows = [
        Row(c["id"], c["title"], datetime.fromisoformat(c["updated_at"]))
        for c in data["conversations"]
    ]
    shown = panel(
        rows,
        current=data["current"],
        now=datetime.fromisoformat(data["now"]).astimezone(zone),
        texts=frame_texts("de"),
    )
    document = render(
        shell_input(
            {"title": "Gespräch"},
            nav_current="/",
            lang="de",
            theme="system",
            sidebar="pinned",
            csrf_token=TOKEN,
            display_name="Anna Beispiel",
            roles=["work-user"],
            admin=False,
            catalog=None,
            installation_name="papaia",
            mail=False,
            panel=shown,
        )
    )
    return _body(document) + "\n"


def delete_dialog(name: str) -> str:
    """The kit's pattern 5 for one object deleted for good, with the id the front end uses."""
    template = reference_environment().from_string(
        '{% import "pk/components.html" as pk with context %}'
        '{{ pk.destructive_dialog(name, id="work-delete") }}'
    )
    return template.render(pk_lang="de", pk_csrf=TOKEN, name=name).strip() + "\n"


def test_the_panel_body_is_the_shared_fixture() -> None:
    assert panel_body(_data()) == (FIXTURES / "panel-body.de.html").read_text(encoding="utf-8")


def test_the_day_groups_count_in_the_zone_of_the_workplace() -> None:
    berlin = panel_body(_data())
    labels = re.findall(r'<h3 id="pk-panel-g\d" class="pk-nav-group">([^<]+)</h3>', berlin)
    assert labels == ["Heute", "Gestern", "Letzte 7 Tage", "Älter"]
    # In UTC the same moment is still 7 March: the conversation of 23:50 in Berlin is today.
    utc = panel_body({**_data(), "time_zone": "UTC"})
    labels = re.findall(r'<h3 id="pk-panel-g\d" class="pk-nav-group">([^<]+)</h3>', utc)
    assert labels == ["Heute", "Letzte 7 Tage", "Älter"]


def test_the_delete_dialog_is_the_kits_pattern_5() -> None:
    expected = (FIXTURES / "delete-dialog.de.html").read_text(encoding="utf-8")
    assert delete_dialog("Protokoll Teamrunde") == expected


def _sign_in(client: TestClient) -> TestClient:
    client.get("/auth/login", follow_redirects=False)
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def test_without_script_the_rows_lead_to_their_pages(signed_in: TestClient) -> None:
    cid: str = signed_in.post("/api/v1/conversations", json={"title": "Bericht"}).json()["id"]
    page = signed_in.get(f"/c/{cid}").text
    body = _body(page)
    row = f'<a href="/c/{cid}" aria-current="page"><span class="pk-label">Bericht</span></a>'
    assert row in body
    assert f'<a class="pk-menu-item" href="/c/{cid}/rename">Umbenennen</a>' in body
    # Pattern 5: the destructive action is a link to the dialog page, never a form of its own.
    assert f'<a class="pk-menu-item" href="/c/{cid}/delete" data-pk-destructive>Löschen</a>' in body
    assert "<form" not in body
    more = 'class="pk-btn pk-panel-more" data-pk-variant="ghost" data-pk-size="sm" href="/c">Alle'
    assert more in page


def test_the_route_table_names_the_zone_and_the_actions_of_the_panel(
    make_client: Callable[..., TestClient],
) -> None:
    body = _sign_in(make_client()).get("/api/v1/frame").json()
    assert body["time_zone"] == "Europe/Berlin"
    assert body["panel"] == {"rename": "Umbenennen", "delete": "Löschen"}
    dialogs = [p["path"] for p in body["pages"] if p["dialog"]]
    assert dialogs == ["/c/{id}/delete", "/analyses/{id}/delete"]
    english = _sign_in(make_client(time_zone="America/New_York"))
    body = english.get("/api/v1/frame", headers={"Accept-Language": "en"}).json()
    assert body["time_zone"] == "America/New_York"
    assert body["panel"] == {"rename": "Rename", "delete": "Delete"}
