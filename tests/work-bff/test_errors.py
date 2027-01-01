"""Every error answer is the kit's envelope `error.v1`; internal codes are translated by one table
and stay in the log."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path as FilePath
from typing import Any

import pytest
from fastapi.testclient import TestClient
from papaia_kit.errors import ErrorClass, build_envelope, class_for_code, is_known_code

import work_bff
from conftest import FakeLiteLLM, assert_envelope
from work_bff.db import MessageTool
from work_bff.engine.llm import LLMError
from work_bff.engine.turns import tool_dict
from work_bff.errors import TABLE, Path, Source, by_status, shown_code, translate

H, T, D, L, M, P = Source.HTTP, Source.TURN, Source.DATASET, Source.LLM, Source.MAIL, Source.MCP
F = Source.FILE
A, SETUP, LIST, TOOL, CALLBACK = Path.ANY, Path.SETUP, Path.MODEL_LIST, Path.TOOL, Path.CALLBACK

# Every internal code, where it arises, and the envelope code and status it becomes.
MAPPING: list[tuple[Source, str, Path, str, int]] = [
    # The workplace's session and guards.
    (H, "not_signed_in", A, "PK-AUTH-001", 401),
    (H, "session_ended", A, "PK-AUTH-001", 401),
    (H, "missing_role", A, "PK-ACCESS-001", 403),
    (H, "csrf_failed", A, "WORK-AUTH-001", 409),
    (H, "not_found", A, "PK-ACCESS-001", 404),
    (T, "not_found", A, "PK-ACCESS-001", 404),
    # Conversations, models, steps and settings.
    (H, "model_not_allowed", A, "WORK-CHAT-001", 422),
    (H, "no_model", A, "WORK-CHAT-002", 403),
    (L, "model_error", LIST, "WORK-CHAT-101", 503),
    (L, "model_error", A, "WORK-CHAT-003", 502),
    (L, "model_unreachable", LIST, "WORK-CHAT-101", 503),
    (L, "model_unreachable", A, "WORK-CHAT-003", 503),
    (L, "model_timeout", LIST, "WORK-CHAT-101", 504),
    (L, "model_timeout", A, "WORK-CHAT-003", 504),
    (L, "empty_answer", A, "WORK-CHAT-003", 502),
    (L, "model_empty", A, "WORK-CHAT-003", 502),
    (L, "class_exceeded", A, "PK-CLASS-001", 403),
    (L, "invalid_data_class", A, "PK-INPUT-001", 422),
    (L, "route_class_unknown", A, "WORK-CHAT-003", 503),
    (H, "message_too_long", A, "WORK-CHAT-005", 422),
    (H, "message_empty", A, "PK-INPUT-001", 422),
    (H, "turn_running", A, "WORK-CHAT-004", 409),
    (T, "nothing_to_regenerate", A, "PK-CONFLICT-001", 409),
    (T, "conversation_changed", A, "PK-CONFLICT-001", 409),
    (T, "action_not_found", A, "WORK-CHAT-006", 409),
    (H, "invalid_settings", A, "PK-INPUT-001", 422),
    (H, "bad_page_token", A, "PK-INPUT-001", 422),
    # Dictation.
    (H, "voice_format", A, "PK-INPUT-001", 422),
    (H, "recording_empty", A, "PK-INPUT-001", 422),
    (H, "recording_too_large", A, "PK-INPUT-001", 422),
    (H, "speech_busy", A, "PK-RATE-001", 429),
    (H, "file_sent", A, "PK-CONFLICT-001", 409),
    (H, "unknown_tool", A, "PK-INPUT-001", 422),
    (H, "preset_removed", A, "PK-CONFLICT-001", 409),
    (H, "preset_changed", A, "PK-CONFLICT-001", 409),
    (H, "no_new_version", A, "PK-CONFLICT-001", 409),
    (H, "preset_limit", A, "PK-CONFLICT-001", 409),
    (H, "own_presets_off", A, "PK-ACCESS-001", 403),
    (H, "traces_off", A, "PK-CONFLICT-001", 409),
    (H, "traces_held", A, "PK-CONFLICT-001", 409),
    (H, "exclusion_off", A, "PK-CONFLICT-001", 409),
    (H, "debug_pending", A, "PK-CONFLICT-001", 409),
    (H, "debug_decided", A, "PK-CONFLICT-001", 409),
    # Projects.
    (H, "project_limit", A, "PK-CONFLICT-001", 409),
    (F, "project_full", A, "PK-CONFLICT-001", 409),
    # Analyses.
    (H, "file_too_large", A, "WORK-ANALYSIS-001", 422),
    (H, "file_empty", A, "WORK-ANALYSIS-003", 422),
    (D, "file_too_large", A, "WORK-ANALYSIS-001", 422),
    (D, "too_many_rows", A, "WORK-ANALYSIS-001", 422),
    (D, "too_many_columns", A, "WORK-ANALYSIS-001", 422),
    (D, "unsupported_format", A, "WORK-ANALYSIS-002", 422),
    (D, "unreadable_file", A, "WORK-ANALYSIS-003", 422),
    (D, "file_empty", A, "WORK-ANALYSIS-003", 422),
    (D, "no_rows", A, "WORK-ANALYSIS-003", 422),
    # Files of a conversation.
    (F, "file_empty", A, "PK-INPUT-001", 422),
    (F, "file_too_large", A, "PK-INPUT-001", 422),
    (F, "too_many_files", A, "PK-INPUT-001", 422),
    (F, "storage_full", A, "PK-INPUT-001", 422),
    (F, "too_many_pages", A, "PK-INPUT-001", 422),
    (F, "too_many_scanned_pages", A, "PK-INPUT-001", 422),
    (F, "image_too_large", A, "PK-INPUT-001", 422),
    (F, "content_too_large", A, "PK-INPUT-001", 422),
    (F, "unsupported_type", A, "PK-INPUT-001", 422),
    (F, "encrypted", A, "PK-INPUT-001", 422),
    (F, "unreadable", A, "PK-INPUT-001", 422),
    (F, "extraction_off", A, "PK-INPUT-001", 422),
    (F, "file_missing", A, "PK-CONFLICT-001", 409),
    (F, "extraction_unavailable", A, "PK-UPSTREAM-001", 503),
    (F, "busy", A, "PK-UPSTREAM-001", 503),
    (F, "timeout", A, "PK-UPSTREAM-001", 504),
    (F, "extraction_failed", A, "PK-UPSTREAM-001", 502),
    (F, "keep_off", A, "PK-CONFLICT-001", 409),
    (F, "keep_empty", A, "PK-INPUT-001", 422),
    (F, "keep_too_long", A, "PK-INPUT-001", 422),
    (F, "keep_busy", A, "PK-RATE-001", 429),
    (F, "keep_class", A, "PK-CLASS-001", 403),
    (F, "keep_failed", A, "PK-UPSTREAM-001", 502),
    (F, "keep_left", A, "PK-UPSTREAM-001", 502),
    (F, "keep_timeout", A, "PK-UPSTREAM-001", 504),
    # Mail.
    (H, "mail_disabled", A, "PK-ACCESS-001", 404),
    (M, "not_found", A, "PK-ACCESS-001", 404),
    (M, "password_missing", A, "PK-INPUT-001", 422),
    (M, "kind_mismatch", A, "PK-INPUT-001", 422),
    (M, "outlook_not_configured", A, "PK-ACCESS-001", 404),
    (M, "search_not_supported", A, "PK-INPUT-001", 400),
    (M, "send_not_configured", A, "PK-CONFLICT-001", 409),
    (M, "credentials_unreadable", A, "WORK-MAIL-007", 409),
    (M, "too_many_accounts", A, "WORK-MAIL-006", 429),
    (M, "conversation_failed", A, "PK-CONFLICT-001", 409),
    (M, "not_configured", A, "PK-INTERNAL-001", 500),
    (M, "plaintext_not_allowed", A, "WORK-MAIL-003", 422),
    (M, "port_not_allowed", A, "WORK-MAIL-003", 422),
    (M, "host_not_allowed", A, "WORK-MAIL-003", 422),
    (M, "host_unknown", SETUP, "WORK-MAIL-002", 422),
    (M, "host_unknown", A, "WORK-MAIL-101", 502),
    (M, "tls_certificate", SETUP, "WORK-MAIL-002", 422),
    (M, "tls_certificate", A, "WORK-MAIL-101", 502),
    (M, "tls_failed", SETUP, "WORK-MAIL-002", 422),
    (M, "tls_failed", A, "WORK-MAIL-101", 502),
    (M, "timeout", SETUP, "WORK-MAIL-002", 422),
    (M, "timeout", A, "WORK-MAIL-101", 504),
    (M, "connect_failed", SETUP, "WORK-MAIL-002", 422),
    (M, "connect_failed", A, "WORK-MAIL-101", 502),
    (M, "connection_lost", SETUP, "WORK-MAIL-002", 422),
    (M, "connection_lost", A, "WORK-MAIL-101", 502),
    (M, "protocol_error", SETUP, "WORK-MAIL-002", 422),
    (M, "protocol_error", A, "WORK-MAIL-101", 502),
    (M, "starttls_unsupported", SETUP, "WORK-MAIL-002", 422),
    (M, "starttls_unsupported", A, "WORK-MAIL-101", 502),
    (M, "auth_failed", A, "WORK-MAIL-001", 422),
    (M, "recipients_refused", A, "WORK-MAIL-004", 422),
    (M, "sender_refused", A, "WORK-MAIL-004", 422),
    (M, "send_failed", A, "WORK-MAIL-101", 502),
    (M, "too_large", A, "WORK-MAIL-005", 422),
    (M, "reauth_required", A, "WORK-MAIL-007", 409),
    (M, "busy", A, "WORK-MAIL-101", 503),
    (M, "oauth_failed", A, "WORK-MAIL-101", 502),
    # Integrations: routes for people and for administrators.
    (H, "mcp_off", A, "PK-ACCESS-001", 404),
    (H, "server_not_allowed", A, "PK-ACCESS-001", 404),
    (H, "too_many_tools", A, "WORK-MCP-002", 422),
    (H, "no_personal_key", A, "PK-CONFLICT-001", 409),
    (H, "credentials_off", A, "WORK-MCP-003", 403),
    (H, "url_invalid", A, "PK-INPUT-001", 422),
    (H, "external_off", A, "PK-INPUT-001", 422),
    (H, "https_required", A, "PK-INPUT-001", 422),
    (H, "not_internal", A, "PK-INPUT-001", 422),
    (H, "audience_missing", A, "PK-INPUT-001", 422),
    (H, "above_catalogue_class", A, "PK-INPUT-001", 422),
    (H, "server_removed", A, "PK-CONFLICT-001", 409),
    (H, "not_discovered", A, "PK-CONFLICT-001", 409),
    (H, "state_conflict", A, "PK-CONFLICT-001", 409),
    (H, "from_directory", A, "PK-ACCESS-001", 403),
    (H, "tool_not_found", A, "PK-CONFLICT-001", 409),
    # The return from a sign-in at a provider.
    (H, "cancelled", A, "WORK-AUTH-002", 409),
    (H, "expired", A, "WORK-AUTH-002", 409),
    (H, "invalid", A, "WORK-AUTH-002", 409),
    (H, "unavailable", A, "PK-ACCESS-001", 404),
    # Integrations: their servers, providers and tool calls.
    (P, "sign_in_required", A, "WORK-MCP-001", 403),
    (P, "credentials_off", A, "WORK-MCP-003", 403),
    (P, "https_required", A, "WORK-MCP-003", 403),
    (P, "not_internal", A, "WORK-MCP-003", 403),
    (P, "not_discovered", A, "WORK-MCP-003", 403),
    (P, "not_approved", A, "WORK-MCP-003", 403),
    (P, "no_person", A, "WORK-MCP-003", 403),
    (P, "exchange_refused", A, "WORK-MCP-003", 403),
    (P, "stopped", A, "WORK-MCP-101", 503),
    (P, "no_token", A, "WORK-MCP-003", 403),
    (P, "foreign_issuer", A, "WORK-MCP-003", 403),
    (P, "key_missing", A, "WORK-MCP-003", 403),
    (P, "not_registered", A, "WORK-MCP-003", 403),
    (P, "host_not_allowed", A, "WORK-MCP-003", 403),
    (P, "not_oauth", A, "PK-CONFLICT-001", 409),
    (P, "session_ended", A, "PK-AUTH-001", 401),
    (P, "exchange_failed", A, "WORK-AUTH-101", 502),
    (P, "identity_revoked", A, "PK-IDENTITY-001", 401),
    (P, "auth_required", A, "WORK-MCP-102", 403),
    (P, "forbidden", A, "WORK-MCP-102", 403),
    (P, "unreachable", A, "WORK-MCP-101", 502),
    (P, "timeout", A, "WORK-MCP-101", 504),
    (P, "server_error", A, "WORK-MCP-101", 502),
    (P, "session_expired", A, "WORK-MCP-101", 502),
    (P, "protocol_error", A, "WORK-MCP-101", 502),
    (P, "host_unknown", A, "WORK-MCP-101", 502),
    (P, "registration_failed", A, "WORK-MCP-101", 502),
    (P, "rpc_error", TOOL, "WORK-MCP-004", 422),
    (P, "rpc_error", A, "WORK-MCP-101", 502),
    (P, "result_too_large", A, "WORK-MCP-004", 422),
    (P, "tool_error", A, "WORK-MCP-004", 422),
    (P, "class_exceeded", A, "PK-CLASS-001", 403),
    (P, "unavailable", A, "PK-ACCESS-001", 404),
    (P, "protocol_unsupported", A, "WORK-MCP-103", 409),
    (P, "no_sign_in", A, "WORK-MCP-005", 422),
    (P, "no_resource_metadata", A, "WORK-MCP-005", 422),
    (P, "resource_mismatch", A, "WORK-MCP-005", 422),
    (P, "no_authorization_server", A, "WORK-MCP-005", 422),
    (P, "no_authorization_metadata", A, "WORK-MCP-005", 422),
    (P, "pkce_unsupported", A, "WORK-MCP-005", 422),
    (P, "metadata_invalid", A, "WORK-MCP-005", 422),
    (P, "registration_unsupported", A, "WORK-MCP-005", 422),
    (P, "cimd_unavailable", A, "WORK-MCP-005", 422),
    (P, "issuer_mismatch", A, "WORK-MCP-005", 422),
    (P, "issuer_mismatch", CALLBACK, "WORK-AUTH-002", 409),
    (P, "issuer_missing", A, "WORK-AUTH-002", 409),
    (P, "token_failed", A, "WORK-AUTH-002", 409),
    (P, "client_id_missing", A, "PK-INPUT-001", 422),
]

CID = "work-test-0001"


@pytest.mark.parametrize(
    ("source", "internal", "path", "code", "status"),
    MAPPING,
    ids=[f"{s.value}:{c}@{p.value}" for s, c, p, _, _ in MAPPING],
)
def test_translation_table(
    source: Source, internal: str, path: Path, code: str, status: int
) -> None:
    target = translate(source, internal, path)
    envelope = build_envelope(target.code, correlation_id=CID, status=target.status)
    assert (envelope.code, envelope.status) == (code, status)


def test_the_table_holds_exactly_the_mapping() -> None:
    assert set(TABLE) == {(s, c, p) for s, c, p, _, _ in MAPPING}


def test_every_row_is_a_known_code_with_an_allowed_status() -> None:
    for key, target in TABLE.items():
        assert is_known_code(target.code), key
        # build_envelope refuses a status outside the class of the code.
        build_envelope(target.code, correlation_id=CID, status=target.status)


def _raised(pattern: str) -> set[str]:
    root = FilePath(work_bff.__file__).parent
    found: set[str] = set()
    for file in root.rglob("*.py"):
        found.update(re.findall(pattern, file.read_text(encoding="utf-8")))
    return found


@pytest.mark.parametrize(
    ("source", "patterns"),
    [
        (H, [r'detail="([a-z_]+)"', r'not_completed\("([a-z_]+)"\)']),
        (T, [r'TurnError\("([a-z_]+)"']),
        (D, [r'DatasetError\("([a-z_]+)"']),
        (L, [r'LLMError\("([a-z_]+)"', r'WorkError\.of\(Source\.LLM, "([a-z_]+)"']),
        (M, [r'MailError\("([a-z_]+)"']),
        (F, [r'FileRefused\(\s*"([a-z_]+)"']),
        (P, [r'McpError\("([a-z_]+)"', r'_failed\(\s*f?"[^"]*",\s*[\w.]+,\s*"([a-z_]+)"']),
    ],
)
def test_every_raised_code_has_a_row(source: Source, patterns: list[str]) -> None:
    raised = set().union(*(_raised(p) for p in patterns))
    assert raised, source
    missing = sorted(code for code in raised if (source, code, Path.ANY) not in TABLE)
    assert missing == []


def test_only_the_workplace_session_answers_401() -> None:
    # work-web starts a new sign-in on every 401; a third party's refusal must not cause it.
    for (source, internal, _), target in TABLE.items():
        if class_for_code(target.code) is ErrorClass.UNAUTHENTICATED:
            assert source is Source.HTTP or (source, internal) == (P, "session_ended")
        # The identity provider refusing the token exchange because the session's own token is
        # no longer active: the workplace's session has ended there.
        if class_for_code(target.code) is ErrorClass.IDENTITY_REVOKED:
            assert (source, internal) == (P, "identity_revoked")
    assert translate(P, "a_new_refusal", status=401).status == 403
    assert translate(M, "a_new_refusal", status=401).status == 403
    assert translate(H, "a_new_refusal", status=401).code == "PK-AUTH-001"


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (401, "PK-AUTH-001", 401),
        (403, "PK-ACCESS-001", 403),
        (404, "PK-ACCESS-001", 404),
        (405, "PK-INPUT-001", 400),
        (400, "PK-INPUT-001", 400),
        (413, "PK-INPUT-001", 422),
        (409, "PK-CONFLICT-001", 409),
        (429, "PK-RATE-001", 429),
        (502, "PK-UPSTREAM-001", 502),
        (504, "PK-UPSTREAM-001", 504),
        (500, "PK-INTERNAL-001", 500),
    ],
)
def test_answers_by_status(status: int, code: str, expected: int) -> None:
    target = by_status(status)
    envelope = build_envelope(target.code, correlation_id=CID, status=target.status)
    assert (envelope.code, envelope.status) == (code, expected)


def test_stored_codes_are_shown_as_envelope_codes() -> None:
    assert shown_code(L, None) is None
    assert shown_code(L, "model_timeout") == "WORK-CHAT-003"
    assert shown_code(L, "WORK-CHAT-003") == "WORK-CHAT-003"
    assert shown_code(P, "rpc_error", TOOL) == "WORK-MCP-004"

    def line(status: str, error: str | None) -> dict[str, Any]:
        row = MessageTool(
            id="t1", message_id="m1", position=0, tool="search", status=status, error=error
        )
        return tool_dict(row)

    stopped = line("failed", "stopped")
    assert (stopped["status"], stopped["error"], stopped["error_class"]) == ("stopped", None, None)
    old = line("failed", "rpc_error")
    assert (old["error"], old["error_class"]) == ("WORK-MCP-004", "invalid_input")
    new = line("failed", "WORK-MCP-001")
    assert (new["error"], new["error_class"]) == ("WORK-MCP-001", "forbidden_or_not_found")


# --- answers ----------------------------------------------------------------------------------


def test_framework_answers_are_envelopes(signed_in: TestClient) -> None:
    assert_envelope(signed_in.get("/api/v1/nothing-here"), "PK-ACCESS-001", 404)
    not_allowed = signed_in.delete("/api/v1/models")
    assert_envelope(not_allowed, "PK-INPUT-001", 400)
    assert not_allowed.headers["allow"] == "GET"
    refused = signed_in.post("/api/v1/conversations", json={"title": "x" * 5000})
    assert_envelope(refused, "PK-INPUT-001", 422)
    # The person's input does not come back.
    assert "xxxxx" not in refused.text


def test_answers_need_a_session(client: TestClient) -> None:
    body = assert_envelope(client.get("/api/v1/conversations"), "PK-AUTH-001", 401)
    assert body["retryable"] is False


def test_language_of_the_envelope(signed_in: TestClient) -> None:
    german = signed_in.get("/api/v1/conversations/unknown").json()
    english = signed_in.get(
        "/api/v1/conversations/unknown", headers={"Accept-Language": "en-GB,en;q=0.9"}
    ).json()
    assert german["message"] == build_envelope("PK-ACCESS-001", correlation_id=CID).message
    assert (
        english["message"] == build_envelope("PK-ACCESS-001", correlation_id=CID, lang="en").message
    )


def test_the_answer_carries_the_correlation_id_of_the_request(signed_in: TestClient) -> None:
    response = signed_in.get(
        "/api/v1/conversations/unknown", headers={"X-Papaia-Correlation-Id": CID}
    )
    assert assert_envelope(response, "PK-ACCESS-001", 404)["correlation_id"] == CID


def test_model_list_failure(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def unreachable() -> list[str]:
        raise LLMError("model_unreachable", "connect to litellm:4000 refused")

    monkeypatch.setattr(signed_in.app.state.work.llm, "models", unreachable)  # type: ignore[attr-defined]
    with caplog.at_level(logging.INFO, logger="work_bff.errors"):
        response = signed_in.get("/api/v1/models", headers={"X-Papaia-Correlation-Id": CID})
    body = assert_envelope(response, "WORK-CHAT-101", 503)
    assert body["retryable"] is True
    assert "litellm" not in response.text
    # The cause is in the log, with the correlation id support is given.
    logged = [r.getMessage() for r in caplog.records if CID in r.getMessage()]
    assert any("model_unreachable" in m and "litellm:4000" in m for m in logged)


def test_unexpected_failure(
    make_client: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = make_client(raise_server_exceptions=False)
    client.get("/auth/login")

    async def broken() -> list[str]:
        raise RuntimeError("internal state that must not leave the server")

    monkeypatch.setattr(client.app.state.work.llm, "models", broken)  # type: ignore[attr-defined]
    with caplog.at_level(logging.ERROR, logger="work_bff.errors"):
        response = client.get("/api/v1/models", headers={"X-Papaia-Correlation-Id": CID})
    assert_envelope(response, "PK-INTERNAL-001", 500)
    assert "internal state" not in response.text
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert CID in record.getMessage()
    assert record.exc_info is not None


def test_stored_failures_from_before_the_envelope(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    fake_llm.status = 500
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})
    url = signed_in.app.state.work.settings.database_url  # type: ignore[attr-defined]
    with sqlite3.connect(url.split("///", 1)[1]) as conn:
        conn.execute("UPDATE messages SET error = 'model_timeout' WHERE status = 'failed'")
    [_, answer] = signed_in.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert (answer["error"], answer["error_class"]) == ("WORK-CHAT-003", "upstream_unavailable")
