"""The images and work-web's nginx template: one web build for both images, the kit's files from
the locked wheel, the manifest where work-bff reads it, what nginx serves itself and what it
forwards to work-bff, the headers it adds, and TLS at its port and towards work-bff."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from papaia_kit.ui.shell import ASSET_ROOT

from work_bff.config import Settings
from work_bff.frame.pages import PAGES
from work_bff.frame.routes import dist_files

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "docker"
START = "# --- web build: identical in work-web.Dockerfile and work-bff.Dockerfile ---"
END = "# --- end of the web build ---"
UPSTREAM = "http://work-bff:8000"
ISSUER = "https://auth.example.org/realms/papaia"
TLS_SCRIPT = DOCKER / "nginx" / "work-tls.envsh"
UPSTREAM_SCRIPT = DOCKER / "nginx" / "work-upstream.envsh"
# The settings with a default in the image; the template takes the second as it is, and the
# start scripts make the rest of its variables from WORK_BFF_UPSTREAM and the TLS settings.
SETTINGS = {"WORK_BFF_UPSTREAM", "WORK_OIDC_ISSUER"}
RENDERED = {
    TLS_SCRIPT: {"WORK_NGINX_LISTEN", "WORK_NGINX_TLS", "WORK_NGINX_UPSTREAM_TLS"},
    UPSTREAM_SCRIPT: {"WORK_NGINX_RESOLVER", "WORK_NGINX_BFF"},
}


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
    assert "FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS web" in stage
    assert "RUN npm ci --ignore-scripts --workspace src/work-web" in stage


def test_npm_never_runs_on_an_emulated_platform() -> None:
    # Under QEMU, npm ci of the arm64 build could hang for good (signal 4, Illegal instruction);
    # every stage from the Node image runs on the build platform instead.
    for name in ("work-web", "work-bff"):
        stages = re.findall(r"^FROM (.+) AS (\S+)$", _dockerfile(name), re.M)
        node = [(image, stage) for image, stage in stages if "${NODE_IMAGE}" in image]
        assert node, name
        for image, stage in node:
            assert image == "--platform=$BUILDPLATFORM ${NODE_IMAGE}", (name, stage)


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
    stage = web.split("FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS kit", 1)[1].split(
        "\nFROM ", 1
    )[0]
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
    assert names == {"WORK_OIDC_ISSUER"}.union(*RENDERED.values())
    final = _final_stage(_dockerfile("work-web"))
    # The entrypoint substitutes defined variables only: each setting needs a default in the
    # image, and the start scripts export the others on every start.
    for name in SETTINGS:
        assert re.search(rf"\b{name}=", final), name
    for script, rendered in RENDERED.items():
        exported = re.findall(r"^export (.+)$", script.read_text(encoding="utf-8"), re.M)
        assert len(exported) == 1
        assert set(exported[0].split()) == rendered
    compose = yaml.safe_load((DOCKER / "docker-compose.yml").read_text(encoding="utf-8"))
    web = compose["services"]["work-web"]
    assert web["environment"]["WORK_OIDC_ISSUER"] == "${WORK_OIDC_ISSUER:-}"
    assert web["depends_on"] == {"work-bff": {"condition": "service_healthy"}}


def test_every_file_the_images_copy_from_docker_is_in_the_build_context() -> None:
    # .dockerignore leaves docker/ out of the context and lets through what the images copy.
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "docker" in ignored
    sources = [
        (name, source)
        for name in ("work-bff", "work-web")
        for source in re.findall(r"^COPY (?:--chmod=\S+ )?(docker/\S+) ", _dockerfile(name), re.M)
    ]
    assert len(sources) == 5
    assert [(name, source) for name, source in sources if f"!{source}" not in ignored] == []


@pytest.mark.parametrize("script", RENDERED, ids=lambda script: script.name)
def test_work_web_sources_the_start_scripts_before_the_template_is_rendered(script: Path) -> None:
    final = _final_stage(_dockerfile("work-web"))
    # The entrypoint sources the executable *.envsh files of /docker-entrypoint.d/ and runs its
    # scripts in sorted order; 20-envsubst-on-templates.sh renders the template.
    copied = re.search(
        rf"^COPY --chmod=0755 docker/nginx/{re.escape(script.name)} /docker-entrypoint\.d/(\S+)$",
        final,
        re.M,
    )
    assert copied
    assert copied.group(1).endswith(".envsh")
    assert sorted([copied.group(1), "20-envsubst-on-templates.sh"])[0] == copied.group(1)


@pytest.mark.parametrize(
    ("name", "command"),
    [
        ("work-bff", '["python", "-m", "work_bff.healthcheck"]'),
        ("work-web", '["work-web-healthcheck"]'),
    ],
)
def test_the_health_checks_follow_the_scheme(name: str, command: str) -> None:
    final = _final_stage(_dockerfile(name))
    checks = re.findall(r"^HEALTHCHECK .*\\\n  CMD (.+)$", final, re.M)
    assert checks == [command]
    if name == "work-web":
        script = "COPY --chmod=0755 docker/nginx/healthcheck.sh /usr/local/bin/work-web-healthcheck"
        assert script in final


def test_work_bff_has_time_to_migrate_before_it_counts_as_unhealthy() -> None:
    final = _final_stage(_dockerfile("work-bff"))
    (options,) = re.findall(r"^HEALTHCHECK (.*)\\$", final, re.M)
    period = re.search(r"--start-period=(\d+)s", options)
    assert period and int(period.group(1)) >= 600


# --- reproducible builds (docs/release.md) ---------------------------------------------------


def test_work_bff_compiles_the_bytecode_from_hashes_of_the_sources() -> None:
    stage = _dockerfile("work-bff").split(" AS build\n", 1)[1].split("\nFROM ", 1)[0]
    assert "UV_COMPILE_BYTECODE=0" in stage
    assert "COPY docker/reproducible_venv.py /tmp/reproducible_venv.py" in stage
    assert "python -I /tmp/reproducible_venv.py /opt/venv" in stage
    assert "compileall -q -j 0 --invalidation-mode unchecked-hash" in stage
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!docker/reproducible_venv.py" in ignored


def test_the_journals_local_copy_is_a_volume_of_its_own_owned_by_work() -> None:
    """A new named volume takes over the folder's owner, so uid 999 can write the local copy."""
    local = Settings.model_fields["erasure_local_dir"].default
    final = _final_stage(_dockerfile("work-bff"))
    assert re.search(rf"install -d -o 999 -g 999 -m 0700 .*{re.escape(local)}$", final, re.M)
    compose = yaml.safe_load((DOCKER / "docker-compose.yml").read_text(encoding="utf-8"))
    assert f"work-erasure:{local}" in compose["services"]["work-bff"]["volumes"]
    assert "work-erasure" in compose["volumes"]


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


PLAIN = {"WORK_NGINX_LISTEN": "8080", "WORK_NGINX_TLS": "", "WORK_NGINX_UPSTREAM_TLS": ""}
RESOLVER = "resolver 127.0.0.11 valid=10s;\n    resolver_timeout 5s;"


def _render(
    issuer: str = ISSUER, upstream: str = UPSTREAM, rendered: dict[str, str] | None = None
) -> str:
    """The template as the entrypoint renders it; without `rendered`, as for plain HTTP."""
    conf = (DOCKER / "nginx" / "default.conf.template").read_text(encoding="utf-8")
    values = {
        "WORK_OIDC_ISSUER": issuer,
        "WORK_NGINX_RESOLVER": RESOLVER,
        "WORK_NGINX_BFF": upstream.removesuffix("/"),
        **(rendered or PLAIN),
    }
    for name, value in values.items():
        conf = conf.replace(f"${{{name}}}", value)
    return conf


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
    # Through the variable, so that nginx looks the name up again (test_work_web_address.py).
    assert "proxy_pass $work_bff;" in location.body
    assert "try_files" not in location.body


def test_work_bffs_address_is_looked_up_again_after_ten_seconds() -> None:
    conf = _render()
    server_level = _server(conf).split("\n    location ", 1)[0]
    assert f'    set $work_bff "{UPSTREAM}";\n' in server_level
    assert "    resolver 127.0.0.11 valid=10s;\n" in server_level
    # A fixed name anywhere would be looked up once, when nginx starts.
    assert set(re.findall(r"^\s+proxy_pass ([^;]+);", conf, re.M)) == {"$work_bff"}


@pytest.mark.parametrize("uri", SERVED)
def test_nginx_serves_the_built_files_itself(uri: str) -> None:
    location = _pick(_locations(_render()), uri)
    # The browser's own request for a symbol gets the workplace's.
    expected = "/favicon.svg" if uri == "/favicon.ico" else "$uri"
    assert location.body.strip() == f"try_files {expected} =404;"


def test_nginx_keeps_work_bffs_metrics_off_the_edge() -> None:
    location = _pick(_locations(_render()), "/metrics")
    assert location.body.strip() == "return 404;"
    # Only the exact path: a document of that name prefix still reaches work-bff.
    assert "proxy_pass" in _pick(_locations(_render()), "/metricsx").body


def test_the_api_keeps_its_stream_settings() -> None:
    body = _pick(_locations(_render()), "/api/v1/conversations/1/messages").body
    for line in ("proxy_buffering off;", "proxy_read_timeout 900s;", "client_max_body_size 21m;"):
        assert line in body
    # An upload is passed on as it arrives: the container's /tmp does not hold the largest one.
    assert "proxy_request_buffering off;" in body


def test_a_recording_is_passed_on_as_it_arrives_and_only_so_large() -> None:
    body = _pick(_locations(_render()), "/api/v1/dictation").body
    for line in (
        "client_max_body_size 5m;",
        "proxy_request_buffering off;",
        "proxy_pass $work_bff;",
    ):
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
        "Permissions-Policy": '"camera=(), microphone=(self), geolocation=()"',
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
        "media-src": "'self' blob:",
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


# --- TLS: work-web's listener and its calls to work-bff --------------------------------------

needs_sh = pytest.mark.skipif(
    os.name == "nt" or shutil.which("sh") is None, reason="the image's scripts need POSIX sh"
)
# Sources the script as the entrypoint does and prints what the template takes.
SOURCE = (
    '. "$1" && printf "%s\\n@@\\n" "$WORK_NGINX_LISTEN" "$WORK_NGINX_TLS" '
    '"$WORK_NGINX_UPSTREAM_TLS"'
)


def _source(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed arguments, the script of this repository
        ["sh", "-c", SOURCE, "sh", str(TLS_SCRIPT)],  # noqa: S607 - sh from PATH
        env={"PATH": os.environ.get("PATH", ""), "WORK_BFF_UPSTREAM": UPSTREAM, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def _tls(**env: str) -> dict[str, str]:
    run = _source(env)
    assert run.returncode == 0, run.stderr
    listen, tls, upstream, rest = run.stdout.split("\n@@\n")
    assert rest == ""
    return {
        "WORK_NGINX_LISTEN": listen,
        "WORK_NGINX_TLS": tls,
        "WORK_NGINX_UPSTREAM_TLS": upstream,
    }


def _refused(**env: str) -> str:
    run = _source(env)
    assert (run.returncode, run.stdout) == (1, ""), run.stderr
    return run.stderr.strip()


def _directives(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


@pytest.fixture
def files(tmp_path: Path) -> dict[str, str]:
    for name in ("tls.crt", "tls.key", "ca.crt"):
        (tmp_path / name).write_text("placeholder\n", encoding="utf-8")
    return {
        "cert": str(tmp_path / "tls.crt"),
        "key": str(tmp_path / "tls.key"),
        "ca": str(tmp_path / "ca.crt"),
    }


@needs_sh
def test_without_tls_settings_nginx_listens_in_plain_http() -> None:
    assert _tls() == PLAIN
    assert _tls(WORK_TLS_CERT_FILE="", WORK_TLS_KEY_FILE="", WORK_BFF_CA_FILE="") == PLAIN


@needs_sh
def test_a_certificate_and_its_key_make_nginx_serve_https_only(files: dict[str, str]) -> None:
    rendered = _tls(WORK_TLS_CERT_FILE=files["cert"], WORK_TLS_KEY_FILE=files["key"])
    assert rendered["WORK_NGINX_LISTEN"] == "8080 ssl"
    assert _directives(rendered["WORK_NGINX_TLS"]) == [
        f"ssl_certificate {files['cert']};",
        f"ssl_certificate_key {files['key']};",
        "ssl_protocols TLSv1.3;",
    ]
    assert rendered["WORK_NGINX_UPSTREAM_TLS"] == ""
    server = _server(_render(rendered=rendered))
    # One listener, and it speaks TLS.
    assert re.findall(r"^    listen (.+);$", server, re.M) == ["8080 ssl"]


@needs_sh
@pytest.mark.parametrize(
    ("upstream", "name"),
    [
        ("https://work-bff:8000", "work-bff"),
        ("https://papaia-work-bff:8000/", "papaia-work-bff"),
        ("https://work-bff.internal", "work-bff.internal"),
    ],
)
def test_an_https_upstream_is_checked_against_the_ca_and_its_name(
    files: dict[str, str], upstream: str, name: str
) -> None:
    rendered = _tls(WORK_BFF_UPSTREAM=upstream, WORK_BFF_CA_FILE=files["ca"])
    assert _directives(rendered["WORK_NGINX_UPSTREAM_TLS"]) == [
        "proxy_ssl_verify on;",
        f"proxy_ssl_trusted_certificate {files['ca']};",
        "proxy_ssl_verify_depth 2;",
        f"proxy_ssl_name {name};",
        "proxy_ssl_server_name on;",
        "proxy_ssl_protocols TLSv1.3;",
    ]
    conf = _render(upstream=upstream, rendered=rendered)
    server_level = _server(conf).split("\n    location ", 1)[0]
    assert "    proxy_ssl_verify on;\n" in server_level
    # Every location that forwards inherits the check; none turns it off or changes it.
    locations = _locations(conf)
    assert all("proxy_ssl" not in location.body for location in locations)
    assert {_pick(locations, uri).pattern for uri in ("/api/v1/me", "/c/1")} == {"/api/", "/"}


@needs_sh
@pytest.mark.parametrize(
    ("given", "message"),
    [
        ({"WORK_TLS_CERT_FILE": "cert"}, "WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE go together"),
        ({"WORK_TLS_KEY_FILE": "key"}, "WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE go together"),
        (
            {"WORK_TLS_CERT_FILE": "cert", "WORK_TLS_KEY_FILE": "missing"},
            "WORK_TLS_KEY_FILE (/no/such/tls.key) is not a file the image's user",
        ),
        (
            {"WORK_TLS_CERT_FILE": "tls.crt", "WORK_TLS_KEY_FILE": "key"},
            "WORK_TLS_CERT_FILE must be an absolute path",
        ),
        (
            {"WORK_TLS_CERT_FILE": "/run/x;listen 80", "WORK_TLS_KEY_FILE": "key"},
            "WORK_TLS_CERT_FILE may hold letters, digits and . _ / - only",
        ),
        (
            {"WORK_BFF_UPSTREAM": "https://work-bff:8000"},
            "WORK_BFF_UPSTREAM is an https URL: WORK_BFF_CA_FILE names the CA",
        ),
        ({"WORK_BFF_CA_FILE": "ca"}, "WORK_BFF_CA_FILE is set, but WORK_BFF_UPSTREAM is not"),
        (
            {"WORK_BFF_UPSTREAM": "https://[::1]:8000", "WORK_BFF_CA_FILE": "ca"},
            "WORK_BFF_UPSTREAM needs a host name",
        ),
        ({"WORK_BFF_UPSTREAM": "work-bff:8000"}, "WORK_BFF_UPSTREAM must be an http or https URL"),
    ],
)
def test_a_half_or_broken_configuration_stops_the_start(
    files: dict[str, str], given: dict[str, str], message: str
) -> None:
    named = {"cert": files["cert"], "key": files["key"], "ca": files["ca"]}
    named["missing"] = "/no/such/tls.key"
    env = {name: named.get(value, value) for name, value in given.items()}
    assert _refused(**env).startswith(f"work-web: {message}")


@needs_sh
@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="root reads every file")
def test_a_key_the_user_cannot_read_stops_the_start(files: dict[str, str]) -> None:
    Path(files["key"]).chmod(0)
    message = _refused(WORK_TLS_CERT_FILE=files["cert"], WORK_TLS_KEY_FILE=files["key"])
    assert message.startswith(f"work-web: WORK_TLS_KEY_FILE ({files['key']}) is not a file")


# Prints what work-upstream.envsh makes of WORK_BFF_UPSTREAM.
SOURCE_UPSTREAM = '. "$1" && printf "%s\\n@@\\n" "$WORK_NGINX_BFF" "$WORK_NGINX_RESOLVER"'


def _source_upstream(upstream: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed arguments, the script of this repository
        ["sh", "-c", SOURCE_UPSTREAM, "sh", str(UPSTREAM_SCRIPT)],  # noqa: S607 - sh from PATH
        env={"PATH": os.environ.get("PATH", ""), "WORK_BFF_UPSTREAM": upstream},
        capture_output=True,
        text=True,
        check=False,
    )


@needs_sh
@pytest.mark.parametrize(
    ("upstream", "address"),
    [
        ("http://papaia-work-bff:8000", "http://papaia-work-bff:8000"),
        ("https://papaia-work-bff:8000/", "https://papaia-work-bff:8000"),
        ("http://work_bff", "http://work_bff"),
        ("http://192.0.2.10:8000", "http://192.0.2.10:8000"),
        ("http://[2001:db8::10]:8000", "http://[2001:db8::10]:8000"),
        # A name of /etc/hosts, which nginx's resolver does not read.
        ("http://localhost:8000", "http://127.0.0.1:8000"),
    ],
)
def test_the_address_of_work_bff_for_nginx(upstream: str, address: str) -> None:
    run = _source_upstream(upstream)
    assert run.returncode == 0, run.stderr
    given, resolver, rest = run.stdout.split("\n@@\n")
    assert (given, rest) == (address, "")
    servers, timeout = _directives(resolver)
    assert re.fullmatch(r"resolver (?:(?:[0-9.]+|\[[0-9a-f:]+\]) )+valid=10s;", servers)
    assert timeout == "resolver_timeout 5s;"


@needs_sh
@pytest.mark.parametrize(
    ("upstream", "message"),
    [
        ("", "must be an http or https URL"),
        ("work-bff:8000", "must be an http or https URL"),
        ("http://", "is <scheme>://<host>[:<port>], without a path"),
        ("http://:8000", "is <scheme>://<host>[:<port>], without a path"),
        ("http://work-bff:8000/work", "is <scheme>://<host>[:<port>], without a path"),
        ('http://work-bff:8000";return 200', "is <scheme>://<host>[:<port>], without a path"),
        ("http://work-bff:8000/$uri", "is <scheme>://<host>[:<port>], without a path"),
    ],
)
def test_an_address_nginx_cannot_take_stops_the_start(upstream: str, message: str) -> None:
    run = _source_upstream(upstream)
    assert (run.returncode, run.stdout) == (1, "")
    assert run.stderr.strip() == f"work-web: WORK_BFF_UPSTREAM {message}"


@needs_sh
@pytest.mark.parametrize(
    ("env", "arguments"),
    [
        ({}, ["http://127.0.0.1:8080/healthz"]),
        (
            {"WORK_TLS_CERT_FILE": "/run/papaia/tls/tls.crt"},
            ["--no-check-certificate", "https://127.0.0.1:8080/healthz"],
        ),
    ],
)
def test_work_webs_health_check_asks_with_the_listeners_scheme(
    tmp_path: Path, env: dict[str, str], arguments: list[str]
) -> None:
    wget = tmp_path / "wget"
    wget.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$WGET_ARGUMENTS"\n', encoding="utf-8")
    wget.chmod(0o755)
    run = subprocess.run(  # noqa: S603 - fixed arguments, the script of this repository
        ["sh", str(DOCKER / "nginx" / "healthcheck.sh")],  # noqa: S607 - sh from PATH
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}",
            "WGET_ARGUMENTS": str(tmp_path / "arguments"),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    called = (tmp_path / "arguments").read_text(encoding="utf-8").split()
    assert called == ["-q", "-O", "/dev/null", *arguments]


def test_the_tls_override_mounts_each_services_folder_and_switches_the_upstream() -> None:
    override = yaml.safe_load((DOCKER / "docker-compose.tls.yml").read_text(encoding="utf-8"))
    services = override["services"]
    for name in ("work-bff", "work-web"):
        service = services[name]
        assert service["volumes"] == [
            f"${{WORK_TLS_DIR:?set WORK_TLS_DIR in docker/.env}}/{name}:/run/papaia/tls:ro"
        ]
        assert service["environment"]["WORK_TLS_CERT_FILE"] == "/run/papaia/tls/tls.crt"
        assert service["environment"]["WORK_TLS_KEY_FILE"] == "/run/papaia/tls/tls.key"
    web = services["work-web"]["environment"]
    assert web["WORK_BFF_CA_FILE"] == "/run/papaia/tls/ca.crt"
    # work-web reaches work-bff under its service name, which work-bff's certificate names.
    compose = yaml.safe_load((DOCKER / "docker-compose.yml").read_text(encoding="utf-8"))
    assert web["WORK_BFF_UPSTREAM"] == "https://work-bff:8000"
    assert "work-bff" in compose["services"]
    example = (DOCKER / ".env.example").read_text(encoding="utf-8")
    assert "\nWORK_TLS_DIR=\n" in example
