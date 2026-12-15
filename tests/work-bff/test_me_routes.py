"""`/settings`, `/profile` and `/connections` with and without papaia Me (concept §9.4, §10.2)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ME = "https://me.example.test"


def _catalogue_with_me(tmp_path: Path) -> Path:
    """The catalogue of the kit's reference frame, which names papaia Me."""
    source = files("papaia_kit") / "_data/contract/shell/inputs/panel-anna-de-light.json"
    catalog = json.loads(source.read_text(encoding="utf-8"))["catalog"]
    assert any(ui["id"] == "me" for service in catalog["services"] for ui in service.get("ui", []))
    path = tmp_path / "services.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    return path


def _signed_in(client: TestClient) -> TestClient:
    assert client.get("/auth/login", follow_redirects=False).status_code == 303
    return client


def _nav_hrefs(page: str) -> list[str]:
    nav = page.split('data-pk-zone="nav"', 1)[1].split("</nav>", 1)[0]
    # The links only: the symbol of a row is a `use` with an `href` of its own.
    return re.findall(r'<a\b[^>]*?\bhref="([^"]*)"', nav)


@pytest.mark.parametrize(
    ("path", "target"),
    [("/settings", f"{ME}/groups/papaia-work"), ("/profile", f"{ME}/account")],
)
def test_with_papaia_me_settings_and_profile_move_there(
    make_client: Callable[..., TestClient], tmp_path: Path, path: str, target: str
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue_with_me(tmp_path)))
    response = client.get(path, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (308, target)
    assert response.headers["cache-control"] == "no-store"
    head = client.head(path, follow_redirects=False)
    assert head.status_code == 308


def test_with_papaia_me_the_front_end_learns_its_pages(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = _signed_in(make_client(mcp_directory_file=str(_catalogue_with_me(tmp_path))))
    assert client.get("/api/v1/me").json()["me_pages"] == {
        "settings": f"{ME}/groups/papaia-work",
        "profile": f"{ME}/account",
    }
    rows = _nav_hrefs(client.get("/").text)
    assert "/settings" not in rows
    assert "/connections" in rows
    # Mailboxes and tool sign-ins stay in the workplace (concept D33).
    assert client.get("/connections").status_code == 200


def test_without_papaia_me_the_workplace_keeps_its_pages(signed_in: TestClient) -> None:
    assert signed_in.get("/api/v1/me").json()["me_pages"] is None
    for path in ("/settings", "/profile", "/connections"):
        response = signed_in.get(path, follow_redirects=False)
        assert response.status_code == 200, path
        assert '<div id="work-root"' in response.text
    rows = _nav_hrefs(signed_in.get("/").text)
    assert rows[-2:] == ["/connections", "/settings"]
