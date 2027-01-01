"""Error codes of the answers: the kit's envelope `error.v1` (papaia-kit, `papaia_kit.errors`).

work-bff keeps its internal codes (`HTTPException` details of its routes, `MailError`, `McpError`,
`LLMError`, `TurnError`, `DatasetError`). They and the details that come with them, such as a mail
server's reply or a model service's error text, go to the log with the correlation id and never
into an answer; with a receiver of traces not even to the log what a model service or a tool server
says of an error (`LLMClient`, `McpToolBox`). `TABLE` translates an internal code, per source and
path, into the code and status of the envelope; the browser rebuilds the texts from code and class.

Some codes mean different things depending on where they arise (a mail connection that fails
while an account is saved or while it is used, a model failing on the list or on a call). They are
translated where the path is known, with `WorkError.of(..., path=...)`; the exception handlers
(`work_bff.error_handlers`) only use the path `Path.ANY`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from papaia_kit.errors import class_for_code, is_well_formed_code

logger = logging.getLogger(__name__)


class Source(StrEnum):
    """Where an internal code comes from: the same word means different things per source."""

    HTTP = "http"  # HTTPException of work-bff's own routes, guards and sign-in returns
    TURN = "turn"  # TurnError: preparing a conversation step
    DATASET = "dataset"  # DatasetError: reading an uploaded table
    LLM = "llm"  # LLMError: the model service
    MAIL = "mail"  # MailError: mail servers and the mail provider
    MCP = "mcp"  # McpError and the outcomes of a tool call
    FILE = "file"  # FileRefused: a file of a conversation


class Path(StrEnum):
    """Where a code arose, for the codes whose meaning depends on it."""

    ANY = "*"
    # Mail: an account is saved and its servers are checked (otherwise: the account is in use).
    SETUP = "setup"
    # Model service: the list of models (otherwise: a model call).
    MODEL_LIST = "list"
    # Integration: a tool call in a conversation, and the return from the sign-in at its provider
    # (otherwise: listing, discovery and administration).
    TOOL = "tool"
    CALLBACK = "callback"


@dataclass(frozen=True, slots=True)
class Target:
    """Envelope code and status; `status` None is the default status of the code's class."""

    code: str
    status: int | None = None


_A = Path.ANY
_AUTH = Target("PK-AUTH-001")
_NOT_FOUND = Target("PK-ACCESS-001")
_FORBIDDEN = Target("PK-ACCESS-001", 403)
_INPUT = Target("PK-INPUT-001")
_CONFLICT = Target("PK-CONFLICT-001")
_SIGN_IN_NOT_DONE = Target("WORK-AUTH-002")
_MODEL_LIST = Target("WORK-CHAT-101", 503)
_MAIL_SETUP = Target("WORK-MAIL-002")
_MAIL_UPSTREAM = Target("WORK-MAIL-101", 502)
_MCP_SETUP = Target("WORK-MCP-003", 403)
_MCP_UPSTREAM = Target("WORK-MCP-101", 502)
_MCP_SIGN_IN_KIND = Target("WORK-MCP-005")
_FILE_SERVICE = Target("PK-UPSTREAM-001", 503)

# Mail connection failures: the server details just entered are wrong while an account is saved;
# the server fails while the account is in use.
_MAIL_CONNECTION = (
    "host_unknown",
    "tls_certificate",
    "tls_failed",
    "connect_failed",
    "connection_lost",
    "protocol_error",
    "starttls_unsupported",
)

TABLE: Mapping[tuple[Source, str, Path], Target] = {
    # --- the workplace's session and guards -----------------------------------------------------
    (Source.HTTP, "not_signed_in", _A): _AUTH,
    (Source.HTTP, "session_ended", _A): _AUTH,
    (Source.HTTP, "missing_role", _A): _FORBIDDEN,
    (Source.HTTP, "csrf_failed", _A): Target("WORK-AUTH-001"),
    (Source.HTTP, "not_found", _A): _NOT_FOUND,
    # --- conversations, models and settings -----------------------------------------------------
    (Source.HTTP, "model_not_allowed", _A): Target("WORK-CHAT-001"),
    (Source.HTTP, "no_model", _A): Target("WORK-CHAT-002", 403),
    (Source.HTTP, "message_too_long", _A): Target("WORK-CHAT-005"),
    (Source.HTTP, "message_empty", _A): _INPUT,
    (Source.HTTP, "turn_running", _A): Target("WORK-CHAT-004"),
    (Source.HTTP, "invalid_settings", _A): _INPUT,
    (Source.HTTP, "bad_page_token", _A): _INPUT,
    # --- dictation ------------------------------------------------------------------------------
    (Source.HTTP, "voice_format", _A): _INPUT,
    (Source.HTTP, "recording_empty", _A): _INPUT,
    (Source.HTTP, "recording_too_large", _A): _INPUT,
    (Source.HTTP, "speech_busy", _A): Target("PK-RATE-001"),
    (Source.HTTP, "file_sent", _A): _CONFLICT,
    (Source.TURN, "not_found", _A): _NOT_FOUND,
    (Source.TURN, "nothing_to_regenerate", _A): _CONFLICT,
    (Source.TURN, "conversation_changed", _A): _CONFLICT,
    (Source.TURN, "action_not_found", _A): Target("WORK-CHAT-006"),
    (Source.LLM, "model_error", _A): Target("WORK-CHAT-003", 502),
    (Source.LLM, "model_error", Path.MODEL_LIST): _MODEL_LIST,
    (Source.LLM, "model_unreachable", _A): Target("WORK-CHAT-003", 503),
    (Source.LLM, "model_unreachable", Path.MODEL_LIST): _MODEL_LIST,
    (Source.LLM, "model_timeout", _A): Target("WORK-CHAT-003", 504),
    (Source.LLM, "model_timeout", Path.MODEL_LIST): Target("WORK-CHAT-101", 504),
    (Source.LLM, "empty_answer", _A): Target("WORK-CHAT-003", 502),
    (Source.LLM, "model_empty", _A): Target("WORK-CHAT-003", 502),
    # The model gateway judged the request's data class (papaia ADR 0031): above the class of
    # the model's route (also the workplace's own check before the call), a header it does not
    # take, or no class known for the route.
    (Source.LLM, "class_exceeded", _A): Target("PK-CLASS-001", 403),
    (Source.LLM, "invalid_data_class", _A): _INPUT,
    (Source.LLM, "route_class_unknown", _A): Target("WORK-CHAT-003", 503),
    # --- analyses -------------------------------------------------------------------------------
    (Source.HTTP, "file_too_large", _A): Target("WORK-ANALYSIS-001"),
    (Source.HTTP, "file_empty", _A): Target("WORK-ANALYSIS-003"),
    (Source.DATASET, "file_too_large", _A): Target("WORK-ANALYSIS-001"),
    (Source.DATASET, "too_many_rows", _A): Target("WORK-ANALYSIS-001"),
    (Source.DATASET, "too_many_columns", _A): Target("WORK-ANALYSIS-001"),
    (Source.DATASET, "unsupported_format", _A): Target("WORK-ANALYSIS-002"),
    (Source.DATASET, "unreadable_file", _A): Target("WORK-ANALYSIS-003"),
    (Source.DATASET, "file_empty", _A): Target("WORK-ANALYSIS-003"),
    (Source.DATASET, "no_rows", _A): Target("WORK-ANALYSIS-003"),
    # --- files of a conversation ----------------------------------------------------------------
    # The kit has no codes for them: the answer names the reason as `contract_code`, which for a
    # refusal of the extraction service is the code of its contract.
    **{
        (Source.FILE, code, _A): _INPUT
        for code in (
            "file_empty",
            "file_too_large",
            "too_many_files",
            "storage_full",
            "too_many_pages",
            "too_many_scanned_pages",
            "image_too_large",
            "content_too_large",
            "unsupported_type",
            "encrypted",
            "unreadable",
            "extraction_off",
        )
    },
    # A file that is named to be sent is not there (any more).
    (Source.FILE, "file_missing", _A): _CONFLICT,
    (Source.FILE, "extraction_unavailable", _A): _FILE_SERVICE,
    (Source.FILE, "busy", _A): _FILE_SERVICE,
    (Source.FILE, "timeout", _A): Target("PK-UPSTREAM-001", 504),
    # A file kept among the person's own documents (`files/keep.py`).
    (Source.FILE, "keep_off", _A): _CONFLICT,
    (Source.FILE, "keep_empty", _A): _INPUT,
    (Source.FILE, "keep_too_long", _A): _INPUT,
    (Source.FILE, "keep_busy", _A): Target("PK-RATE-001"),
    (Source.FILE, "keep_class", _A): Target("PK-CLASS-001", 403),
    (Source.FILE, "keep_failed", _A): Target("PK-UPSTREAM-001", 502),
    (Source.FILE, "keep_left", _A): Target("PK-UPSTREAM-001", 502),
    (Source.FILE, "keep_timeout", _A): Target("PK-UPSTREAM-001", 504),
    (Source.FILE, "extraction_failed", _A): Target("PK-UPSTREAM-001", 502),
    # --- mail -----------------------------------------------------------------------------------
    (Source.HTTP, "mail_disabled", _A): _NOT_FOUND,
    (Source.MAIL, "not_found", _A): _NOT_FOUND,
    (Source.MAIL, "password_missing", _A): _INPUT,
    (Source.MAIL, "kind_mismatch", _A): _INPUT,
    (Source.MAIL, "outlook_not_configured", _A): _NOT_FOUND,
    (Source.MAIL, "search_not_supported", _A): Target("PK-INPUT-001", 400),
    (Source.MAIL, "send_not_configured", _A): _CONFLICT,
    (Source.MAIL, "credentials_unreadable", _A): Target("WORK-MAIL-007"),
    (Source.MAIL, "too_many_accounts", _A): Target("WORK-MAIL-006"),
    (Source.MAIL, "conversation_failed", _A): _CONFLICT,
    (Source.MAIL, "not_configured", _A): Target("PK-INTERNAL-001"),
    (Source.MAIL, "plaintext_not_allowed", _A): Target("WORK-MAIL-003"),
    (Source.MAIL, "port_not_allowed", _A): Target("WORK-MAIL-003"),
    (Source.MAIL, "host_not_allowed", _A): Target("WORK-MAIL-003"),
    **{(Source.MAIL, code, _A): _MAIL_UPSTREAM for code in _MAIL_CONNECTION},
    **{(Source.MAIL, code, Path.SETUP): _MAIL_SETUP for code in _MAIL_CONNECTION},
    (Source.MAIL, "timeout", _A): Target("WORK-MAIL-101", 504),
    (Source.MAIL, "timeout", Path.SETUP): _MAIL_SETUP,
    (Source.MAIL, "auth_failed", _A): Target("WORK-MAIL-001"),
    (Source.MAIL, "recipients_refused", _A): Target("WORK-MAIL-004"),
    (Source.MAIL, "sender_refused", _A): Target("WORK-MAIL-004"),
    (Source.MAIL, "send_failed", _A): _MAIL_UPSTREAM,
    (Source.MAIL, "too_large", _A): Target("WORK-MAIL-005"),
    (Source.MAIL, "reauth_required", _A): Target("WORK-MAIL-007"),
    (Source.MAIL, "busy", _A): Target("WORK-MAIL-101", 503),
    (Source.MAIL, "oauth_failed", _A): _MAIL_UPSTREAM,
    (Source.HTTP, "unknown_tool", _A): _INPUT,
    (Source.HTTP, "preset_removed", _A): _CONFLICT,
    (Source.HTTP, "no_new_version", _A): _CONFLICT,
    (Source.HTTP, "preset_changed", _A): _CONFLICT,
    (Source.HTTP, "preset_limit", _A): _CONFLICT,
    (Source.HTTP, "own_presets_off", _A): _FORBIDDEN,
    # --- telemetry ------------------------------------------------------------------------------
    (Source.HTTP, "traces_off", _A): _CONFLICT,
    (Source.HTTP, "traces_held", _A): _CONFLICT,
    (Source.HTTP, "exclusion_off", _A): _CONFLICT,
    (Source.HTTP, "debug_pending", _A): _CONFLICT,
    (Source.HTTP, "debug_decided", _A): _CONFLICT,
    # --- projects -------------------------------------------------------------------------------
    (Source.HTTP, "project_limit", _A): _CONFLICT,
    (Source.FILE, "project_full", _A): _CONFLICT,
    # --- integrations, for people ---------------------------------------------------------------
    (Source.HTTP, "mcp_off", _A): _NOT_FOUND,
    (Source.HTTP, "server_not_allowed", _A): _NOT_FOUND,
    (Source.HTTP, "too_many_tools", _A): Target("WORK-MCP-002"),
    (Source.HTTP, "no_personal_key", _A): _CONFLICT,
    (Source.HTTP, "credentials_off", _A): _MCP_SETUP,
    # The return from a sign-in at a provider (integration or mail provider).
    (Source.HTTP, "cancelled", _A): _SIGN_IN_NOT_DONE,
    (Source.HTTP, "expired", _A): _SIGN_IN_NOT_DONE,
    (Source.HTTP, "invalid", _A): _SIGN_IN_NOT_DONE,
    (Source.HTTP, "unavailable", _A): _NOT_FOUND,
    # --- integrations, for administrators: the form and the approval ----------------------------
    (Source.HTTP, "url_invalid", _A): _INPUT,
    (Source.HTTP, "external_off", _A): _INPUT,
    (Source.HTTP, "https_required", _A): _INPUT,
    (Source.HTTP, "not_internal", _A): _INPUT,
    (Source.HTTP, "audience_missing", _A): _INPUT,
    (Source.HTTP, "above_catalogue_class", _A): _INPUT,
    (Source.HTTP, "server_removed", _A): _CONFLICT,
    (Source.HTTP, "not_discovered", _A): _CONFLICT,
    (Source.HTTP, "state_conflict", _A): _CONFLICT,
    (Source.HTTP, "from_directory", _A): _FORBIDDEN,
    (Source.HTTP, "tool_not_found", _A): _CONFLICT,
    # --- integrations: their servers, providers and tool calls ----------------------------------
    (Source.MCP, "sign_in_required", _A): Target("WORK-MCP-001", 403),
    (Source.MCP, "no_token", _A): _MCP_SETUP,
    (Source.MCP, "foreign_issuer", _A): _MCP_SETUP,
    (Source.MCP, "key_missing", _A): _MCP_SETUP,
    (Source.MCP, "not_registered", _A): _MCP_SETUP,
    (Source.MCP, "host_not_allowed", _A): _MCP_SETUP,
    (Source.MCP, "credentials_off", _A): _MCP_SETUP,
    # Raised while connecting; the administrator's form refuses the same as wrong input.
    (Source.MCP, "not_internal", _A): _MCP_SETUP,
    (Source.MCP, "https_required", _A): _MCP_SETUP,
    (Source.MCP, "not_discovered", _A): _MCP_SETUP,
    # The catalogue entry is not approved for the workplace's client (`azp`), or does not
    # accept persons: nothing to fix in the workplace.
    (Source.MCP, "not_approved", _A): _MCP_SETUP,
    (Source.MCP, "no_person", _A): _MCP_SETUP,
    # The identity provider refuses the token exchange for the server's audience: the
    # workplace's client is not paired with it. A setup gap, not a failing service.
    (Source.MCP, "exchange_refused", _A): _MCP_SETUP,
    # The module providing the catalogue entry is stopped.
    (Source.MCP, "stopped", _A): Target("WORK-MCP-101", 503),
    (Source.MCP, "not_oauth", _A): _CONFLICT,
    # The workplace's own session ended: the only 401 of an integration.
    (Source.MCP, "session_ended", _A): _AUTH,
    (Source.MCP, "exchange_failed", _A): Target("WORK-AUTH-101", 502),
    # The identity provider refused the token exchange: the session's token is no longer active.
    (Source.MCP, "identity_revoked", _A): Target("PK-IDENTITY-001"),
    # The integration refused the person's access: never a 401, which work-web reads as the end
    # of the workplace's own session.
    (Source.MCP, "auth_required", _A): Target("WORK-MCP-102", 403),
    (Source.MCP, "forbidden", _A): Target("WORK-MCP-102", 403),
    (Source.MCP, "unreachable", _A): _MCP_UPSTREAM,
    (Source.MCP, "timeout", _A): Target("WORK-MCP-101", 504),
    (Source.MCP, "server_error", _A): _MCP_UPSTREAM,
    (Source.MCP, "session_expired", _A): _MCP_UPSTREAM,
    (Source.MCP, "protocol_error", _A): _MCP_UPSTREAM,
    (Source.MCP, "host_unknown", _A): _MCP_UPSTREAM,
    (Source.MCP, "registration_failed", _A): _MCP_UPSTREAM,
    (Source.MCP, "rpc_error", _A): _MCP_UPSTREAM,
    (Source.MCP, "rpc_error", Path.TOOL): Target("WORK-MCP-004"),
    (Source.MCP, "result_too_large", _A): Target("WORK-MCP-004"),
    (Source.MCP, "tool_error", _A): Target("WORK-MCP-004"),
    # A server of the platform refused content above the class of the model's route.
    (Source.MCP, "class_exceeded", _A): Target("PK-CLASS-001", 403),
    (Source.MCP, "unavailable", _A): _NOT_FOUND,
    (Source.MCP, "protocol_unsupported", _A): Target("WORK-MCP-103"),
    (Source.MCP, "no_sign_in", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "no_resource_metadata", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "resource_mismatch", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "no_authorization_server", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "no_authorization_metadata", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "pkce_unsupported", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "metadata_invalid", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "registration_unsupported", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "cimd_unavailable", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "issuer_mismatch", _A): _MCP_SIGN_IN_KIND,
    (Source.MCP, "issuer_mismatch", Path.CALLBACK): _SIGN_IN_NOT_DONE,
    (Source.MCP, "issuer_missing", _A): _SIGN_IN_NOT_DONE,
    (Source.MCP, "token_failed", _A): _SIGN_IN_NOT_DONE,
    (Source.MCP, "client_id_missing", _A): _INPUT,
}


def by_status(status: int) -> Target:
    """The kit code for an answer that carries only a status (framework answers, unknown codes)."""
    if status == 401:
        return _AUTH
    if status in (403, 404):
        return Target("PK-ACCESS-001", status)
    if status in (409, 412):
        return Target("PK-CONFLICT-001", status)
    if status == 429:
        return Target("PK-RATE-001")
    if status in (502, 503, 504):
        return Target("PK-UPSTREAM-001", status)
    if 400 <= status < 500:
        # A method the route does not take is a request the person cannot fix by other input.
        return Target("PK-INPUT-001", 400 if status in (400, 405) else 422)
    return Target("PK-INTERNAL-001")


def translate(
    source: Source, internal: str, path: Path = Path.ANY, *, status: int | None = None
) -> Target:
    """Envelope code and status for an internal code; `status` is the fallback for a code the
    table does not know."""
    target = TABLE.get((source, internal, path)) or TABLE.get((source, internal, Path.ANY))
    if target is not None:
        return target
    logger.warning("no envelope code for %s code %r", source.value, internal)
    if status == 401 and source is not Source.HTTP:
        # Only the workplace's own session answers 401; work-web then starts a new sign-in.
        status = 403
    return by_status(status if status is not None else 500)


def class_of(code: str) -> str:
    """The error class of an envelope code, as the envelope and the stream events carry it."""
    return class_for_code(code).value


def shown_code(source: Source, stored: str | None, path: Path = Path.ANY) -> str | None:
    """The envelope code of a stored error. Rows written before the envelope hold the internal
    code; they are translated when they are read."""
    if not stored:
        return None
    if is_well_formed_code(stored):
        return stored
    return translate(source, stored, path).code


class WorkError(Exception):
    """An error answer whose envelope code is known where it is raised.

    `internal` and `detail` go to the log only.
    """

    def __init__(self, target: Target, *, internal: str = "", detail: str = "") -> None:
        super().__init__(target.code)
        self.target = target
        self.internal = internal
        self.detail = detail

    @classmethod
    def of(
        cls,
        source: Source,
        internal: str,
        path: Path = Path.ANY,
        *,
        detail: str = "",
        status: int | None = None,
    ) -> WorkError:
        target = translate(source, internal, path, status=status)
        return cls(target, internal=f"{source.value}:{internal}", detail=detail)
