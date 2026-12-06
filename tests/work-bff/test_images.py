"""The images and work-web's nginx template: one web build for both images, the kit's files from
the locked wheel, the manifest where work-bff reads it, what nginx serves itself and what it
forwards to work-bff, and the headers it adds."""

from __future__ import annotations

import re
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from papaia_kit.ui.shell import ASSET_ROOT

from work_bff.frame.pages import PAGES
from work_bff.frame.routes import dist_files

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "docker"
START = "# --- web build: identical in work-web.Dockerfile and work-bff.Dockerfile ---"
END = "# --- end of the web build ---"
UPSTREAM = "http://work-bff:8000"
ISSUER = "https://auth.example.org/realms/papaia"


def _dockerfile(name: str) -> str:
    return (DOCKER / f"{name}.Dockerfile").read_text(encoding="utf-8")


def _web_stage(text: str) -> str:
    assert text.count(START) == 1 and text.count(END) == 1
    return text.split(START, 1)[1].split(END, 1)[0]


def _arg(text: str, name: str) -> str:
    found = re.search(rf"^ARG {name}=(\S+)$", text, re.MULTILINE)
    assert found, name
    return found.group(1)


def _final_stage(text: str) -> str:
    return text.rsplit("\nFROM ", 1)[1]


# --- the images ------------------------------------------------------------------------------


def test_both_images_build_the_front_end_alike() -> None:
    web, bff = _dockerfile("work-web"), _dockerfile("work-bff")
    assert _web_stage(web) == _web_stage(bff)
    assert _arg(web, "NODE_IMAGE") == _arg(bff, "NODE_IMAGE")
    assert "@sha256:" in _arg(web, "NODE_IMAGE")
    stage = _web_stage(web)
    assert "FROM ${NODE_IMAGE} AS web" in stage
    assert "RUN npm ci --ignore-scripts --workspace src/work-web" in stage


def test_work_bff_carries_the_manifest_where_it_reads_it() -> None:
    bff = _dockerfile("work-bff")
    copied = re.search(
        r"^COPY --from=web /build/src/work-web/dist/\.vite/manifest\.json (\S+)$", bff, re.M
    )
    assert copied
    path = copied.group(1)
    assert f"WORK_WEB_MANIFEST={path}" in _final_stage(bff)
    compose = yaml.safe_load((DOCKER / "docker-compose.yml").read_text(encoding="utf-8"))
    environment = compose["services"]["work-bff"]["environment"]
    assert environment["WORK_WEB_MANIFEST"] == f"${{WORK_WEB_MANIFEST:-{path}}}"
    assert environment["WORK_WEB_DEV_URL"] == "${WORK_WEB_DEV_URL:-}"
    example = (DOCKER / ".env.example").read_text(encoding="utf-8")
    assert f"\nWORK_WEB_MANIFEST={path}\n" in example


def test_work_web_serves_the_build_without_the_manifest() -> None:
    final = _final_stage(_dockerfile("work-web"))
    copies = re.findall(r"^COPY --from=web (.+)$", final, re.M)
    assert copies == [
        "/build/src/work-web/dist/assets/ /usr/share/nginx/html/assets/",
        "/build/src/work-web/dist/favicon.svg /usr/share/nginx/html/",
    ]
    assert not any(".vite" in line for line in re.findall(r"^COPY .+$", final, re.M))


def test_work_web_takes_the_kits_files_from_the_locked_wheel() -> None:
    web = _dockerfile("work-web")
    stage = web.split("FROM ${NODE_IMAGE} AS kit", 1)[1].split("\nFROM ", 1)[0]
    lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    # The version and the digest come from kit.lock, nothing is written down twice.
    assert lock["version"] not in stage
    assert "COPY kit.lock ./" in stage
    assert "sha256sum -c wheel.sha256" in stage
    assert ASSET_ROOT == f"/_kit/{lock['version']}"
    # The folders work-bff serves itself in development, and nothing else of dist/.
    assert {folder for folder, _ in dist_files()} == {"css", "js", "fonts", "icons"}
    assert "for folder in css js fonts icons;" in stage
    assert "COPY --from=kit /kit/html/_kit/ /usr/share/nginx/html/_kit/" in _final_stage(web)


def test_work_web_defines_every_variable_of_the_template() -> None:
    template = (DOCKER / "nginx" / "default.conf.template").read_text(encoding="utf-8")
    names = set(re.findall(r"\$\{([A-Z_]+)\}", template))
    assert names == {"WORK_BFF_UPSTREAM", "WORK_OIDC_ISSUER"}
    final = _final_stage(_dockerfile("work-web"))
    # The entrypoint substitutes defined variables only: each needs a default in the image.
    for name in names:
        assert re.search(rf"\b{name}=", final), name
    compose = yaml.safe_load((DOCKER / "docker-compose.yml").read_text(encoding="utf-8"))
    web = compose["services"]["work-web"]
    assert web["environment"]["WORK_OIDC_ISSUER"] == "${WORK_OIDC_ISSUER:-}"
    assert web["depends_on"] == {"work-bff": {"condition": "service_healthy"}}


# --- reproducible builds (docs/release.md) ---------------------------------------------------


def test_work_bff_compiles_the_bytecode_from_hashes_of_the_sources() -> None:
    stage = _dockerfile("work-bff").split(" AS build\n", 1)[1].split("\nFROM ", 1)[0]
    assert "UV_COMPILE_BYTECODE=0" in stage
    assert "COPY docker/reproducible_venv.py /tmp/reproducible_venv.py" in stage
    assert "python -I /tmp/reproducible_venv.py /opt/venv" in stage
    assert "compileall -q -j 0 --invalidation-mode unchecked-hash" in stage
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!docker/reproducible_venv.py" in ignored


def test_work_bff_writes_the_commits_day_into_shadow() -> None:
    final = _final_stage(_dockerfile("work-bff"))
    users = re.search(r"^RUN groupadd .*\\\n && useradd ", final, re.M)
    assert users
    assert 0 <= final.index("ARG SOURCE_DATE_EPOCH\n") < users.start()


@pytest.mark.parametrize("name", ["work-bff", "work-web"])
def test_the_labels_name_version_commit_and_commit_time(name: str) -> None:
    final = _final_stage(_dockerfile(name))
    for arg, label in (("VERSION", "version"), ("REVISION", "revision"), ("CREATED", "created")):
        assert re.search(rf"^ARG {arg}=\S+$", final, re.M), arg
        assert f'org.opencontainers.image.{label}="${{{arg}}}"' in final
    # Last in the stage: a new commit changes no layer.
    assert final.index("\nARG VERSION=") > max(final.rfind("\nRUN "), final.rfind("\nCOPY "))


# --- nginx -----------------------------------------------------------------------------------


def _render(issuer: str = ISSUER) -> str:
    template = (DOCKER / "nginx" / "default.conf.template").read_text(encoding="utf-8")
    return template.replace("${WORK_BFF_UPSTREAM}", UPSTREAM).replace("${WORK_OIDC_ISSUER}", issuer)


@dataclass(frozen=True)
class Location:
    modifier: str
    pattern: str
    body: str


def _server(conf: str) -> str:
    return conf.split("\nserver {", 1)[1]


def _locations(conf: str) -> list[Location]:
    found = re.findall(
        r"^    location\s+(=|\^~|~|)\s*(\S+)\s*\{\n(.*?)^    \}$", _server(conf), re.M | re.S
    )
    return [Location(modifier, pattern, body) for modifier, pattern, body in found]


def _pick(locations: list[Location], uri: str) -> Location:
    """The location nginx picks for `uri`: exact, then `^~` prefix, then regex, then prefix."""
    for location in locations:
        if location.modifier == "=" and location.pattern == uri:
            return location
    prefixes = [
        loc for loc in locations if loc.modifier in ("", "^~") and uri.startswith(loc.pattern)
    ]
    longest = max(prefixes, key=lambda loc: len(loc.pattern), default=None)
    if longest is not None and longest.modifier == "^~":
        return longest
    for location in locations:
        if location.modifier == "~" and re.search(location.pattern, uri):
            return location
    assert longest is not None, uri
    return longest


def _maps(conf: str) -> dict[str, tuple[str, list[tuple[str, str]]]]:
    """`map` blocks by variable: the source and the entries, quotes removed."""
    maps: dict[str, tuple[str, list[tuple[str, str]]]] = {}
    lines = iter(conf.split("\nserver {", 1)[0].splitlines())
    for line in lines:
        head = re.fullmatch(r'map ("[^"]*"|\S+) (\$\w+) \{', line)
        if head is None:
            continue
        entries = []
        for entry in lines:
            if entry == "}":
                break
            key, value = shlex.split(entry)
            entries.append((key, value.removesuffix(";")))
        maps[head.group(2)] = (head.group(1).strip('"'), entries)
    return maps


def _map_value(conf: str, variable: str, value: str) -> str:
    _, entries = _maps(conf)[variable]
    for key, result in entries:
        if key == "default":
            continue
        if (key.startswith("~") and re.search(key[1:], value)) or key == value:
            return result
    return dict(entries)["default"]


def _document_paths() -> list[str]:
    return [page.path.replace("{", "").replace("}", "") for page in PAGES]


FORWARDED = [
    *_document_paths(),
    "/verbindung",
    "/somewhere/else",
    "/index.html",
    "/.vite/manifest.json",
    "/api/v1/me",
    "/auth/login",
    "/auth/logout",
    "/auth/backchannel-logout",
    "/oauth/client-metadata.json",
    "/_kit/sidebar",
    "/_kit/appearance",
    "/_kit/language",
    "/_kit/signed-out",
    "/_kit/brand/logo",
    "/_kit/specimen",
    "/me",
    "/help",
]
SERVED = [
    "/assets/main-AbC123.js",
    "/assets/main-Def456.css",
    f"{ASSET_ROOT}/css/papaia-kit.css",
    f"{ASSET_ROOT}/js/theme-sync.js",
    f"{ASSET_ROOT}/fonts/x.woff2",
    f"{ASSET_ROOT}/icons/sprite.svg",
    "/favicon.svg",
    "/favicon.ico",
]


@pytest.mark.parametrize("uri", FORWARDED)
def test_nginx_forwards_documents_and_routes_to_work_bff(uri: str) -> None:
    location = _pick(_locations(_render()), uri)
    assert f"proxy_pass {UPSTREAM};" in location.body
    assert "try_files" not in location.body


@pytest.mark.parametrize("uri", SERVED)
def test_nginx_serves_the_built_files_itself(uri: str) -> None:
    location = _pick(_locations(_render()), uri)
    # The browser's own request for a symbol gets the workplace's.
    expected = "/favicon.svg" if uri == "/favicon.ico" else "$uri"
    assert location.body.strip() == f"try_files {expected} =404;"


def test_the_api_keeps_its_stream_settings() -> None:
    body = _pick(_locations(_render()), "/api/v1/conversations/1/messages").body
    for line in ("proxy_buffering off;", "proxy_read_timeout 900s;", "client_max_body_size 12m;"):
        assert line in body


def test_the_headers_come_from_the_server_block_only() -> None:
    conf = _render()
    # add_header in a location would drop the server's headers there.
    assert all("add_header" not in location.body for location in _locations(conf))
    headers = dict(re.findall(r"^    add_header (\S+) (.+?) always;$", _server(conf), re.M))
    assert headers == {
        "Content-Security-Policy": "$work_csp",
        "X-Content-Type-Options": '"nosniff"',
        "Referrer-Policy": "$work_referrer_policy",
        "Permissions-Policy": '"camera=(), microphone=(), geolocation=()"',
        "Cache-Control": "$work_cache_control",
    }


def test_the_policy_allows_the_identity_provider_as_form_action() -> None:
    conf = _render()
    policy = _map_value(conf, "$work_csp", "")
    directives = dict(part.strip().split(" ", 1) for part in policy.split(";"))
    assert directives == {
        "default-src": "'self'",
        "script-src": "'self'",
        "style-src": "'self'",
        "img-src": "'self' data:",
        "font-src": "'self'",
        "connect-src": "'self'",
        "frame-ancestors": "'none'",
        "base-uri": "'self'",
        "form-action": "'self' $work_idp_origin",
        "object-src": "'none'",
    }
    # work-bff's own policy (the page after signing out, the logo) stands where it set one.
    assert _map_value(conf, "$work_csp", "default-src 'none'") == ""
    assert _map_value(conf, "$work_referrer_policy", "") == "same-origin"
    assert _map_value(conf, "$work_referrer_policy", "no-referrer") == ""


@pytest.mark.parametrize(
    ("issuer", "origin"),
    [
        (ISSUER, "https://auth.example.org"),
        ("http://localhost:8080/realms/papaia", "http://localhost:8080"),
        ("https://id.example.org", "https://id.example.org"),
        ("https://id.example.org/'; script-src *", "https://id.example.org"),
        ("https://id.example.org'x/realms/a", ""),
        ("javascript:alert(1)", ""),
        ("", ""),
    ],
)
def test_the_form_action_is_the_issuers_origin(issuer: str, origin: str) -> None:
    conf = _render(issuer)
    source, entries = _maps(conf)["$work_idp_origin"]
    assert source == issuer
    pattern = entries[0][0].removeprefix("~").replace("(?<origin>", "(?P<origin>")
    found = re.search(pattern, issuer)
    assert (found.group("origin") if found else "") == origin


@pytest.mark.parametrize(
    ("uri", "value"),
    [
        ("/assets/main-AbC123.js", "public, max-age=31536000, immutable"),
        (f"{ASSET_ROOT}/css/papaia-kit.css", "public, max-age=31536000, immutable"),
        ("/favicon.svg", "no-cache"),
        ("/favicon.ico", "no-cache"),
        ("/theme-init.js", ""),
        ("/c/1", ""),  # work-bff decides: documents are no-store
        ("/_kit/brand/logo", ""),
    ],
)
def test_built_files_are_immutable_and_work_bff_decides_the_rest(uri: str, value: str) -> None:
    assert _map_value(_render(), "$work_cache_control", uri) == value
