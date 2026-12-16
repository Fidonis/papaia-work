"""work-web follows work-bff's address: nginx of the pinned image with the template and the
start scripts of this repository, between stand-ins for work-bff on a network of its own.

A recreated work-bff gets another address, and its old one can go to any other container. These
tests run real containers; without a Docker engine they are skipped, except in CI.
"""

from __future__ import annotations

import contextlib
import http.client
import os
import re
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tlsfakes import FakeCA, Issued

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "docker" / "nginx"
NAME = "papaia-work-bff"
# The validity of an answer in the template's resolver line, and a second more.
EXPIRED = 11.0


def _docker(*arguments: str, check: bool = True) -> str:
    run = subprocess.run(  # noqa: S603 - fixed arguments of these tests
        ["docker", *arguments],  # noqa: S607 - docker from PATH
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if check and run.returncode != 0:
        raise AssertionError(f"docker {' '.join(arguments)}: {run.stderr.strip()}")
    return run.stdout.strip()


def _linux_engine() -> bool:
    return (
        shutil.which("docker") is not None
        and _docker("version", "--format", "{{.Server.Os}}", check=False) == "linux"
    )


pytestmark = pytest.mark.skipif(
    not os.environ.get("CI") and not _linux_engine(), reason="needs a Docker engine"
)


def _until(ready: Callable[[], bool], what: str, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, f"{what} not within {seconds:.0f} seconds"
        time.sleep(0.2)


@dataclass(frozen=True)
class Answer:
    status: int
    lines: list[str]

    @property
    def server(self) -> str:
        """The stand-in that answered, or the status of nginx's own answer."""
        return self.lines[0] if self.status == 200 else str(self.status)


@dataclass
class Net:
    """A network with a subnet of its own, so a stand-in can take a given address."""

    name: str
    prefix: str
    image: str
    folder: Path
    containers: list[str] = field(default_factory=list)

    def address(self, host: int) -> str:
        return f"{self.prefix}.{host}"

    def run(self, name: str, host: int, *options: str) -> str:
        container = f"{self.name}-{name}"
        self.containers.append(container)
        _docker(
            *("run", "--detach", "--pull", "never", "--name", container),
            *("--network", self.name, "--ip", self.address(host), *options, self.image),
        )
        return container

    def remove(self, name: str) -> None:
        _docker("rm", "--force", f"{self.name}-{name}")

    def stand_in(self, name: str, host: int, alias: str = "", tls: Issued | None = None) -> None:
        """A server on port 8000 that answers with its name and what it received."""
        folder = self.folder / name
        folder.mkdir()
        listen = "listen 8000;"
        options = []
        if tls is not None:
            listen = (
                "listen 8000 ssl; ssl_certificate /tls/tls.crt; ssl_certificate_key /tls/tls.key;"
            )
            for source, target in ((tls.cert, "tls.crt"), (tls.key, "tls.key")):
                copy = folder / target
                shutil.copyfile(source, copy)
                copy.chmod(0o644)
                options += ["--volume", f"{copy}:/tls/{target}:ro"]
        received = "\\n".join(
            f"${variable}"
            for variable in (
                *("request_method", "request_uri", "server_protocol", "http_host"),
                *("http_x_forwarded_proto", "http_x_forwarded_for", "http_cookie"),
            )
        )
        conf = folder / "default.conf"
        conf.write_text(
            f"server {{ {listen} default_type text/plain; merge_slashes off;\n"
            f'  location / {{ return 200 "{name}\\n{received}\\n"; }} }}\n',
            encoding="utf-8",
        )
        conf.chmod(0o644)
        options += ["--volume", f"{conf}:/etc/nginx/conf.d/default.conf:ro"]
        if alias:
            options += ["--network-alias", alias]
        container = self.run(name, host, *options)
        scheme = "https" if tls is not None else "http"
        probe = ("wget", "-q", "-O", "-", "--no-check-certificate", f"{scheme}://127.0.0.1:8000/")
        _until(lambda: _docker("exec", container, *probe, check=False).startswith(name), name)

    def work_web(self, host: int, upstream: str, *options: str) -> Web:
        folder = self.folder / "work-web"
        folder.mkdir()
        # The image copies them with these modes and names (docker/work-web.Dockerfile).
        mounts = (
            ("default.conf.template", "/etc/nginx/templates/default.conf.template", 0o644),
            ("work-tls.envsh", "/docker-entrypoint.d/15-work-tls.envsh", 0o755),
            ("work-upstream.envsh", "/docker-entrypoint.d/16-work-upstream.envsh", 0o755),
        )
        volumes = []
        for source, target, mode in mounts:
            if (NGINX / source).is_file():
                copy = folder / source
                shutil.copyfile(NGINX / source, copy)
                copy.chmod(mode)
                volumes += ["--volume", f"{copy}:{target}:ro"]
        container = self.run(
            *("work-web", host, "--publish", "127.0.0.1::8080", *volumes, *options),
            *("--env", f"WORK_BFF_UPSTREAM={upstream}", "--env", "WORK_OIDC_ISSUER="),
        )
        published = _docker("port", container, "8080/tcp").splitlines()[0]
        web = Web(container, int(published.rsplit(":", 1)[1]))
        _until(lambda: web.status("/healthz") == 200, "work-web's start")
        return web


@dataclass(frozen=True)
class Web:
    container: str
    port: int

    def get(self, uri: str) -> Answer:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        with contextlib.closing(connection):
            # As a browser sends it through the edge proxy; http.client leaves the path alone.
            connection.putrequest("GET", uri, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", "work.example.org")
            connection.putheader("X-Forwarded-Proto", "https")
            connection.putheader("Cookie", "work_session=synthetic")
            connection.endheaders()
            response = connection.getresponse()
            return Answer(response.status, response.read().decode().splitlines())

    def status(self, uri: str) -> int:
        try:
            return self.get(uri).status
        except (OSError, http.client.HTTPException):
            return 0

    def servers(self, requests: int = 16) -> set[str]:
        """Who answers: both locations that forward, over enough connections to meet every
        worker process, each of which keeps answers of the resolver for itself."""
        return {
            self.get(uri).server for _ in range(requests) for uri in ("/api/v1/me", "/auth/login")
        }


@pytest.fixture(scope="module")
def image() -> str:
    """The nginx of work-web's Dockerfile."""
    text = (ROOT / "docker" / "work-web.Dockerfile").read_text(encoding="utf-8")
    found = re.search(r"^ARG NGINX_IMAGE=(\S+)$", text, re.M)
    assert found
    if not _docker("image", "ls", "--quiet", "--no-trunc", found.group(1), check=False):
        for attempt in range(3):
            with contextlib.suppress(AssertionError):
                _docker("pull", "--quiet", found.group(1))
                break
            time.sleep(5 * (attempt + 1))
    return found.group(1)


@pytest.fixture
def net(image: str, tmp_path: Path) -> Iterator[Net]:
    name = f"work-web-address-{secrets.token_hex(4)}"
    for _ in range(20):
        prefix = f"10.{200 + secrets.randbelow(50)}.{secrets.randbelow(256)}"
        if _docker("network", "create", "--subnet", f"{prefix}.0/24", name, check=False):
            break
    else:
        raise AssertionError("no free subnet for the test network")
    made = Net(name, prefix, image, tmp_path)
    try:
        yield made
    finally:
        for container in made.containers:
            _docker("rm", "--force", "--volumes", container, check=False)
        _docker("network", "rm", name)


def test_a_recreated_work_bff_is_reached_at_its_new_address(net: Net) -> None:
    net.stand_in("first", 10, alias=NAME)
    web = net.work_web(20, f"http://{NAME}:8000")
    assert web.servers() == {"first"}
    # work-bff is recreated, and another service has taken its old address meanwhile.
    net.remove("first")
    net.stand_in("stranger", 10)
    net.stand_in("second", 11, alias=NAME)
    time.sleep(EXPIRED)
    assert web.servers() == {"second"}


def test_a_stranger_at_the_old_address_gets_nothing_while_work_bff_is_gone(net: Net) -> None:
    net.stand_in("first", 10, alias=NAME)
    web = net.work_web(20, f"http://{NAME}:8000")
    assert web.servers() == {"first"}
    net.remove("first")
    net.stand_in("stranger", 10)
    time.sleep(EXPIRED)
    assert web.servers(requests=2) == {"502"}


def test_work_web_starts_before_work_bff_can_be_found(net: Net) -> None:
    web = net.work_web(20, f"http://{NAME}:8000")
    assert web.get("/auth/login").status == 502
    net.stand_in("first", 10, alias=NAME)
    _until(lambda: web.status("/auth/login") == 200, "work-bff's first answer")
    assert web.servers() == {"first"}


@pytest.mark.parametrize("by", ["address", "host entry"])
def test_a_work_bff_on_another_machine_has_a_fixed_address(net: Net, by: str) -> None:
    net.stand_in("first", 10)
    if by == "address":
        web = net.work_web(20, f"http://{net.address(10)}:8000")
    else:
        # A name only /etc/hosts knows, as `extra_hosts` writes it.
        host = "work-bff.node-2.example.org"
        web = net.work_web(20, f"http://{host}:8000/", "--add-host", f"{host}:{net.address(10)}")
    assert web.servers() == {"first"}


def test_path_query_and_headers_arrive_as_they_were_sent(net: Net) -> None:
    net.stand_in("first", 10, alias=NAME)
    web = net.work_web(20, f"http://{NAME}:8000")
    for uri in (
        "/",
        "/api/v1/conversations?limit=20&cursor=a%2Fb%3D&q=%C3%BC+x",
        "/api/v1/files/a%2Fb%20c.csv",
        "/api//v1/../v1/me",
        "/c/1?",
        "/auth/callback?code=x.y-z&state=%7B%22a%22%3A1%7D&iss=https%3A%2F%2Fauth.example.org",
        "/_kit/appearance?next=/c/1%23end",
    ):
        server, method, received, protocol, host, scheme, client, cookie = web.get(uri).lines
        assert (server, method, received) == ("first", "GET", uri)
        assert (host, scheme, cookie) == ("work.example.org", "https", "work_session=synthetic")
        assert protocol == ("HTTP/1.1" if uri.startswith("/api/") else protocol)
        assert re.fullmatch(r"[0-9a-f.:]+", client)


def test_over_https_only_work_bffs_certificate_is_accepted(net: Net, tmp_path: Path) -> None:
    ca = FakeCA()
    work_bff = ca.issue(tmp_path / "issued-work-bff", NAME)
    other = ca.issue(tmp_path / "issued-other", "papaia-manager")
    trusted = tmp_path / "ca.crt"
    shutil.copyfile(work_bff.ca, trusted)
    trusted.chmod(0o644)
    net.stand_in("first", 10, alias=NAME, tls=work_bff)
    web = net.work_web(
        *(20, f"https://{NAME}:8000", "--volume", f"{trusted}:/run/papaia/tls/ca.crt:ro"),
        *("--env", "WORK_BFF_CA_FILE=/run/papaia/tls/ca.crt"),
    )
    assert web.servers() == {"first"}
    net.remove("first")
    # A certificate of the same CA for another name: refused, also before the answer expires.
    net.stand_in("stranger", 10, tls=other)
    assert web.servers(requests=2) == {"502"}
    net.stand_in("second", 11, alias=NAME, tls=work_bff)
    time.sleep(EXPIRED)
    assert web.servers() == {"second"}
