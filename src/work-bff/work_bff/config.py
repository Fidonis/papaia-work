"""Configuration from environment variables (prefix `WORK_`), see `.env.example`."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from work_bff.mcp.model import DATA_CLASSES
from work_bff.mcp.net import is_internal_url

# Control, format, private-use, surrogate and line or paragraph separator characters.
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Zl", "Zp"})
# A lower-case host name, as the kit's `ui_set_cookie` takes it for `Domain=`.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_COOKIE_DOMAIN = re.compile(rf"(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WORK_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # A refused value may hold a secret, and the message goes to the log.
        hide_input_in_errors=True,
    )

    # --- Server -------------------------------------------------------------
    listen_host: str = "0.0.0.0"  # noqa: S104 - the container listens on all interfaces
    listen_port: int = 8000
    log_level: str = "INFO"
    forwarded_allow_ips: str = "127.0.0.1"
    # A server certificate (PEM, with its chain) and its key without a passphrase, for example
    # of the platform PKI: with both, work-bff serves https only (TLS 1.3), without them plain
    # HTTP. Read once at start-up.
    tls_cert_file: str | None = None
    tls_key_file: str | None = None
    # The address people open in the browser; redirects after sign-in and sign-out
    # are built from it.
    public_url: str = "http://localhost:5173"

    # --- Secrets and storage ------------------------------------------------
    # Encrypts the tokens kept in a session and keys the pseudonym sent to LiteLLM.
    secret_key: str = Field(min_length=32)
    database_url: str = "sqlite+aiosqlite:///./work.db"

    # --- Sign-in ------------------------------------------------------------
    # `dev` signs everybody in as one fixed person without an identity provider.
    # Local development only.
    auth_mode: Literal["oidc", "dev"] = "oidc"
    oidc_issuer: str = ""
    oidc_client_id: str = "papaia-work"
    oidc_client_secret: str = ""
    # CA bundle for an identity provider with a certificate of its own CA.
    oidc_ca_file: str | None = None
    oidc_scope: str = "openid profile email"
    # The person's account page at the identity provider, linked from the profile page. Empty:
    # Keycloak's account console (<issuer>/account) for an issuer ending in /realms/<name>, no
    # link for other identity providers.
    oidc_account_url: str = ""
    user_role: str = "work-user"
    # Realm role for *Verwaltung*: the approval of MCP servers and their tools.
    admin_role: str = "work-admin"
    # Realm role of the second person who releases debug of all conversations: the platform's role
    # "Bestätigung", which the core puts into the workplace's tokens.
    confirm_role: str = "papaia-confirm"

    dev_user_sub: str = "dev-user"
    dev_user_name: str = "Dev User"
    dev_user_email: str = "dev@example.org"
    # Further roles of the dev person, comma-separated (local development only).
    dev_user_roles: str = "work-admin"

    cookie_secure: bool = True
    session_max_age: int = 12 * 3600
    session_idle_timeout: int = 2 * 3600

    # --- Models -------------------------------------------------------------
    litellm_url: str = "http://litellm:4000"
    litellm_api_key: str = ""
    # Comma-separated allowlist of model ids; empty offers every chat model the key may use.
    models: str = ""
    default_model: str = ""
    llm_timeout: float = 600.0
    models_cache_seconds: int = 60
    # Data classes of the kit scale, for the header x-papaia-data-class of every model request
    # and for the tool servers a conversation offers (engine/classes.py). Text: what a person
    # types (messages, personal notes), `internal` by default. File: uploaded files and tables,
    # the highest class by default. Input: one class for both; it applies to each of the two
    # that is not set itself. Empty counts as not set; read `text_class` and `file_class`.
    # Mail: the mail in the mail assistant and the conversation beside a mailbox.
    text_data_class: str = ""
    file_data_class: str = ""
    input_data_class: str = ""
    mail_data_class: str = "professional_secret"

    # --- Speech (the core's profile voice) ----------------------------------
    # The speech routes of the model gateway the key holds, written by the core while its
    # profile voice is on. Empty: no button to dictate or to read an answer aloud.
    voice_stt_model: str = ""
    voice_tts_model: str = ""
    # The voice an answer is read in, by the language of the interface: names of the speech
    # engine behind `voice_tts_model`. The defaults are voices of the engine the core ships.
    voice_tts_voice_de: str = "Karlsson.wav"
    voice_tts_voice_en: str = "Emily.wav"

    def voice_for(self, locale: str) -> str:
        return self.voice_tts_voice_en if locale == "en" else self.voice_tts_voice_de

    # --- Conversation -------------------------------------------------------
    partner_name: str = "papaia"
    # Replaces the built-in instructions of the default partner when set.
    system_prompt: str = ""
    # Characters of earlier messages sent to the model; older messages are left out.
    context_char_budget: int = 200_000
    # Characters of earlier tool results sent to the model again; the oldest are left out first.
    # Above `mcp_result_chars`, so a result of the last answer still fits.
    context_result_chars: int = Field(default=120_000, ge=0)
    max_message_chars: int = 100_000
    # Tokens (prompt and answer) all model calls of one answer may use before no further tool
    # runs and the model writes its answer; 0: no limit. The call that passes the budget and the
    # final answer still count on top, and a model service that reports no usage has no budget.
    turn_token_budget: int = Field(default=0, ge=0)
    # Retention period in days: conversations, those of analyses and mailboxes included,
    # without activity for longer are deleted (`work_bff.retention`). 0 or empty: none.
    retention_days: int = Field(default=0, ge=0, le=36_500)

    # --- Analysis -----------------------------------------------------------
    analysis_max_bytes: int = 10 * 1024 * 1024
    analysis_max_rows: int = 20_000
    analysis_max_columns: int = 100
    # Characters of an analysis (columns, open view, rows) sent with each question.
    analysis_context_chars: int = 60_000

    # --- Files of a conversation --------------------------------------------
    # The text extraction of the core (`papaia-extract`), which work-bff hands documents and
    # pictures to; it never parses them itself. Empty: text files only.
    extract_url: str = ""
    # Largest file of a conversation. The service has a limit of its own (EXTRACT_MAX_BYTES of
    # the core), and work-web takes no larger request on this path than 21 MiB.
    file_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1, le=20 * 1024 * 1024)
    # Files one message may carry.
    files_per_message: int = Field(default=5, ge=1, le=20)
    # What one person's files and their text may take in work-db.
    files_person_max_bytes: int = Field(default=200 * 1024 * 1024, ge=0)
    # Characters of the files of a conversation sent with each question; the newest first.
    file_context_chars: int = Field(default=100_000, ge=1_000)
    # Largest picture given to a model that accepts pictures; a larger one goes as its text.
    file_picture_max_bytes: int = Field(default=5 * 1024 * 1024, ge=0)
    # The embedding model for the search by meaning in the files of a conversation, the core's
    # alias `papaia-embed`. Empty, or a model the key does not list: search by words only.
    embedding_model: str = "papaia-embed"

    # --- Mail ---------------------------------------------------------------
    # The person's mail accounts are configured in the workplace for now; they move to papaia Me
    # and the connection registry later (concept D11).
    # Encrypts the passwords and tokens of mail accounts in work-db. Comma-separated: the first
    # key encrypts, every key decrypts, so a key can be rotated. Empty switches the mail module
    # off.
    mail_credentials_key: str = ""
    # Mail servers people may enter: comma-separated host names; ".example.org" also allows
    # every host below example.org. Empty allows any host.
    mail_hosts: str = ""
    # Ports people may enter.
    mail_ports: str = "25,110,143,465,587,993,995"
    # Mail servers with addresses in private networks. Off by default: people type in the host,
    # and work-bff must not become a way into the internal network.
    mail_allow_private_hosts: bool = False
    # Connections without TLS (internal relays, local tests).
    mail_allow_plaintext: bool = False
    # CA bundle for mail servers with a certificate of a private CA.
    mail_ca_file: str | None = None
    mail_timeout: float = 20.0
    mail_max_accounts: int = 10
    mail_page_size: int = 50
    # Larger messages show their headers only.
    mail_max_message_bytes: int = 25 * 1024 * 1024
    # Characters of a mail sent to the model for a summary or a reply draft.
    mail_assist_chars: int = 30_000
    # outlook.com through Microsoft Graph: the app registration's client and the tenant
    # ("consumers" for outlook.com, hotmail.com and live.com addresses). Its redirect URI is
    # <WORK_PUBLIC_URL>/api/v1/mail/oauth/microsoft/callback.
    mail_microsoft_client_id: str = ""
    mail_microsoft_client_secret: str = ""
    mail_microsoft_tenant: str = "consumers"

    # --- MCP servers (concept W2) --------------------------------------------
    # The platform services catalogue rendered by the core (papaia.platform-services/1),
    # usually <PAPAIA_CONFIG_DIR>/platform/services.json. Empty: no servers of the
    # installation, only those an administrator adds.
    mcp_directory_file: str = ""
    # The presets of add-ons and the operator, rendered by the core beside that catalogue
    # (`presets.json`). Empty or a missing file: no presets of the installation.
    presets_file: str = ""
    # The models behind the aliases of the gateway, rendered by the core beside that catalogue
    # (`model-names.json`). Empty or a missing file: persons read the aliases.
    model_names_file: str = ""
    # Whether people may write presets of their own, private to them, and use them. Off (or
    # false): the existing ones are kept and can only be listed, deleted and exported.
    own_presets: bool = True
    # Hosts where the person's papaia token (forward, exchange) and identity headers may go,
    # comma-separated; ".example.org" also allows every host below it. Container names without
    # a dot are always internal.
    mcp_internal_hosts: str = ""
    # Allows external servers (added by an administrator, reached over the internet).
    mcp_allow_external: bool = False
    # Encrypts provider tokens, personal keys and client secrets. Comma-separated for
    # rotation. Empty: the modes oauth and key are not available.
    mcp_credentials_key: str = ""
    # CA bundle for internal servers with a certificate of a private CA.
    mcp_ca_file: str | None = None

    # The frame: the installation's name without a platform catalogue (also on the page after
    # signing out), and the time zone of the panel's day groups until the core service prefs
    # gives the person's own.
    installation_name: str = "papaia"
    time_zone: str = "Europe/Berlin"
    # The core service `prefs` (papaia Me's preference store), for example http://prefs:8080:
    # the frame then takes language, appearance and time zone from it with the person's token
    # (exchanged for the audience papaia-prefs) and its forms write there, so every module of
    # the suite shows the same choice. Needs WORK_AUTH_MODE=oidc. Empty: the frame keeps them
    # in work-db (the personal settings) and takes the zone from WORK_TIME_ZONE.
    prefs_url: str = ""
    # The platform domain the frame's cookies `pk_ui` and `pk_sidebar` are set for (a
    # lower-case host name such as papaia.example.org), so the other modules below it see a
    # change on their next page. Empty: cookies of the workplace's own host only.
    cookie_domain: str | None = None

    # --- Front end (work-web) -------------------------------------------------
    # work-bff writes every document. The Vite manifest of work-web's build names the files the
    # document links (in the image /opt/work-web/manifest.json, from the same build as the
    # files work-web serves). Start-up fails without it, unless WORK_WEB_DEV_URL is set.
    web_manifest: str = ""
    # Local development only: the address of Vite's dev server, which people open and which
    # forwards documents, /api, /auth and /_kit to work-bff. Documents then load the modules
    # from it (/@vite/client, /src/dev-preamble.ts, /src/main.tsx) instead of the manifest's
    # files. It must be the origin of WORK_PUBLIC_URL.
    web_dev_url: str = ""

    # Delivery of audit rows to papaia-audit over mutual TLS (client certificate of the audit
    # ingest CA, papaia-ctl audit cert). Without a certificate the rows stay in the outbox of
    # work-db.
    audit_url: str = "https://papaia-audit:8443/v1/ingest"
    audit_cert_file: str | None = None
    audit_key_file: str | None = None
    audit_ca_file: str | None = None
    # Traces of answers for the platform's telemetry add-on (`work_bff.tracing`): the https address
    # of its receiver, to which `/v1/traces` is added, and the CA of its certificate. Measurements
    # only, no content and no person. Empty: off. The secret file holds what the workplace signs in
    # with there; empty: no sign-in. It is no part of the address, which is logged more easily.
    traces_url: str = ""
    traces_ca_file: str | None = None
    traces_secret_file: str | None = None
    # The highest data class debug of all conversations shows in the traces: `internal`, or
    # `personal` where the organisation has settled that with its data protection. The receiver has
    # a limit of its own; content shows only where both allow it. Read `central_max_class`: any
    # other value counts as `internal`, which the start logs.
    traces_central_max_class: str = "internal"
    # The secret of the sign-in for ratings of answers (`work_bff.ratings`) at the same receiver,
    # another one than that of the traces. Empty: answers cannot be rated.
    ratings_secret_file: str | None = None
    # The secret for deletions of traces there (`work_bff.trace_deletions`), again one of its own.
    # Empty: traces are not deleted, and no conversation can be taken out of debug of all.
    deletions_secret_file: str | None = None
    # Hard limit of active tools in a conversation; above the warning the menu says so.
    mcp_max_tools: int = 80
    mcp_warn_tools: int = 40
    # Tool lists and exchanged tokens are dropped after this time without use.
    mcp_idle_seconds: int = 900
    # Seconds for listing tools and probing, and for one tool call.
    mcp_list_timeout: float = 10.0
    mcp_call_timeout: float = 20.0
    # Tool calls per step, bytes of one result from a server, characters of a result sent to
    # the model.
    mcp_max_calls: int = 8
    mcp_max_result_bytes: int = 256 * 1024
    mcp_result_chars: int = 100_000
    # How often the directory is read again.
    mcp_reconcile_seconds: int = 300
    # The catalogue entry of the core's web search (`websearch.web`); empty: none. `on`: the
    # administrator's default of that server decides for a new conversation; `off` or empty:
    # it is off in every new conversation, whatever an administrator or person chose.
    web_search_server: str = ""
    web_search_default: str = ""
    # The catalogue entry of the core's sandbox (`sandbox.code`): code execution and documents
    # (`mcp/sandbox.py`); empty: none.
    sandbox_server: str = ""
    # The catalogue entry of the knowledge search, whose hits are listed as sources with document
    # and pages; empty: its results are shown like those of any other server.
    knowledge_server: str = "qdrant.collections"
    # The calculation tools of the workplace (`mcp/builtin.py`): `on` (also where it is empty),
    # new conversations start with them; `off`: they are offered nowhere.
    calculation_tools: str = "on"
    # The search in attached files (`files/`, the tool `search_files`). On, it is in every new
    # conversation unless a person switches it off; off, offered nowhere, and a long file is cut.
    file_search: str = "on"
    # The automatic choice of tool servers (`mcp/choice.py`), one model request more for each
    # question: `on` (also where it is empty); `off`: nothing is chosen and no switch is shown.
    tool_choice: str = "on"
    # The binding of the tool servers to the knowledge map (`mcp/knowledge_map.py`). Off (default):
    # nothing changes and the map is never called. On, only servers the map returns for the
    # person and the class of the conversation are offered, and the model chooses among them by
    # the map's texts; the map is asked at `knowledge_map_url` with a token for its audience.
    knowledge_map_binding: bool = False
    knowledge_map_url: str = ""
    knowledge_map_audience: str = "mcp-knowledge-map"
    # Seconds the map may take, the token exchange included. A map that is later than this, or
    # answers wrongly, leaves the answer without tool servers.
    knowledge_map_timeout: float = 2.0
    # Seconds an answer of the map is reused for the same person and class, and
    # seconds a failure is remembered so that a map that is down is not asked for every question.
    knowledge_map_cache_seconds: float = 60.0
    knowledge_map_failure_seconds: float = 10.0
    # Whether servers the map marks `unverified`, and servers added by hand (which the map cannot
    # know), are offered. Off by default.
    knowledge_map_allow_unverified: bool = False
    # Whether a server whose class limits the map did not check (no tools listed, or a limit it
    # does not know) is left out. On by default: with a map that has no catalogue limits no tool
    # server is offered until they are declared or this is switched off. The workplace's own
    # class check applies to every server either way.
    knowledge_map_require_class_check: bool = True
    # The most characters of the map's text for one server that go into the choice's request.
    # The map budgets its texts itself (1600 characters): do not set this below that budget.
    knowledge_map_text_chars: int = 1600

    # --- Links --------------------------------------------------------------
    # papaia Me, where settings across the suite live (notifications, deputies, own data).
    me_url: str = ""
    # What the workplace proves itself with at the model gateway for the memory of the platform
    # (`engine/memory.py`), written by papaia-ctl while the core's profile `memory` is on. Empty,
    # or no file there: no memory.
    memory_key_file: str = ""

    # --- papaia Me (personal-area contract, version 2) -----------------------
    # The allow list of the realm sync (`azp-allowlist.json`, mounted read-only): which clients
    # may call the module API for papaia Me under the audience papaia-work-me. Empty: the module
    # API is off and its paths are not found. Tokens are checked against the realm keys of
    # WORK_OIDC_ISSUER, which must then be an https URL.
    me_allowlist_file: str = ""

    # --- Erasure journal (papaia-kit `papaia_kit.erasure`) -------------------
    # The installation's key `security/erasure-hmac` of the core, mounted read-only. Empty: no
    # journal; deletions through papaia Me keep their receipts in work-db as before. Set, every
    # deletion of the person's data is a line in the journal at the backup target, work-bff
    # serves only while its database is not behind the journal, and `erasure-replay` applies
    # the journal again after a restore.
    erasure_key_file: str = ""
    # The backup target's folder `erasure-journal` (bound by the core) and the local copy
    # (volume work-erasure, never backed up); the mirror is optional.
    erasure_target_dir: str = "/var/lib/papaia-backup/erasure-journal"
    erasure_local_dir: str = "/var/lib/papaia-work/erasure"
    erasure_mirror_dir: str = ""
    # `POST /internal/lifecycle` for the core's start gate: a listener of its own on this port,
    # https with a client certificate of WORK_LIFECYCLE_CLIENT_CA_FILE whose name is
    # papaia-lifecycle. 0: no listener; the core runs the same actions as commands
    # (`papaia-work-bff erasure-replay`, `post-restore`).
    lifecycle_port: int = Field(default=0, ge=0, le=65535)
    lifecycle_client_ca_file: str = ""

    @field_validator("own_presets", mode="before")
    @classmethod
    def _empty_keeps_own_presets(cls, value: object) -> object:
        return True if value == "" else value

    @field_validator("retention_days", mode="before")
    @classmethod
    def _empty_is_no_period(cls, value: object) -> object:
        return 0 if value == "" else value

    @field_validator(
        "public_url",
        "litellm_url",
        "oidc_issuer",
        "oidc_account_url",
        "me_url",
        "web_dev_url",
        "prefs_url",
        "extract_url",
    )
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("mail_credentials_key", "mcp_credentials_key")
    @classmethod
    def _check_secret_keys(cls, value: str, info: ValidationInfo) -> str:
        name = f"WORK_{(info.field_name or '').upper()}"
        for key in (k.strip() for k in value.split(",") if k.strip()):
            if key.startswith(("GENERATE_", "CHANGE_ME", "REPLACE_")):
                raise ValueError(f"{name} still holds a placeholder")
            if len(key) < 32:
                raise ValueError(f"every key in {name} needs 32 characters")
        return value

    @field_validator("web_search_default")
    @classmethod
    def _check_web_search_default(cls, value: str) -> str:
        if value not in ("", "on", "off"):
            raise ValueError("WORK_WEB_SEARCH_DEFAULT is on or off")
        return value

    @field_validator("calculation_tools", "tool_choice")
    @classmethod
    def _check_on_or_off(cls, value: str, info: ValidationInfo) -> str:
        if value not in ("", "on", "off"):
            raise ValueError(f"WORK_{(info.field_name or '').upper()} is on or off")
        return value or "on"

    @field_validator("file_search")
    @classmethod
    def _check_file_search(cls, value: str) -> str:
        if value not in ("", "on", "off"):
            raise ValueError("WORK_FILE_SEARCH is on or off")
        return value or "on"

    @field_validator("text_data_class", "file_data_class", "input_data_class", "mail_data_class")
    @classmethod
    def _check_data_class(cls, value: str, info: ValidationInfo) -> str:
        # Exactly as the gateway takes the header: no other spelling, case or white space.
        # Empty is "not set", except for mail, which has a setting of its own only.
        if value not in DATA_CLASSES and (value or info.field_name == "mail_data_class"):
            name = f"WORK_{(info.field_name or '').upper()}"
            raise ValueError(f"{name} must be one of {', '.join(DATA_CLASSES)}")
        return value

    @field_validator("mail_microsoft_tenant")
    @classmethod
    def _check_tenant(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,100}", value):
            raise ValueError("WORK_MAIL_MICROSOFT_TENANT is not a tenant name or id")
        return value

    @field_validator("installation_name")
    @classmethod
    def _check_installation_name(cls, value: str) -> str:
        # The limits of branding.name in the platform catalogue and of the kit's edge pages.
        hidden = any(unicodedata.category(c) in _HIDDEN_CATEGORIES for c in value)
        if not 0 < len(value) <= 60 or hidden:
            raise ValueError("WORK_INSTALLATION_NAME needs 1 to 60 visible characters")
        return value

    @field_validator("time_zone")
    @classmethod
    def _check_time_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("WORK_TIME_ZONE is not a zone of the time zone database") from None
        return value

    @field_validator("extract_url")
    @classmethod
    def _check_extract_url(cls, value: str) -> str:
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("WORK_EXTRACT_URL must be an http or https URL")
        return value

    @field_validator("prefs_url")
    @classmethod
    def _check_prefs_url(cls, value: str) -> str:
        # The core passes an unset variable as an empty value: not configured.
        value = value.strip()
        if not value:
            return value
        try:
            parts = urlsplit(value)
            parts.port  # noqa: B018 - raises on a port that is not a number
        except ValueError:
            parts = None
        if (
            parts is None
            or parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError("WORK_PREFS_URL must be http(s)://host[:port] without credentials")
        return value

    @field_validator("traces_url")
    @classmethod
    def _check_traces_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return value
        try:
            parts = urlsplit(value)
            parts.port  # noqa: B018 - raises on a port that is not a number
        except ValueError:
            parts = None
        if (
            parts is None
            or parts.scheme != "https"
            or not parts.hostname
            or "@" in parts.netloc
            or parts.query
            or parts.fragment
        ):
            raise ValueError("WORK_TRACES_URL must be an https address without credentials")
        return value

    @field_validator("cookie_domain", mode="before")
    @classmethod
    def _check_cookie_domain(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or not _COOKIE_DOMAIN.fullmatch(value):
            raise ValueError(
                "WORK_COOKIE_DOMAIN must be a lower-case host name such as papaia.example.org"
            )
        return value

    @model_validator(mode="after")
    def _check_prefs(self) -> Settings:
        if self.prefs_url and self.auth_mode != "oidc":
            raise ValueError(
                "WORK_PREFS_URL needs WORK_AUTH_MODE=oidc: prefs is called with the person's "
                "token, which the development sign-in does not have"
            )
        return self

    @model_validator(mode="after")
    def _check_cookie_domain_covers_the_host(self) -> Settings:
        # A browser drops a cookie whose Domain does not cover the host that sets it: pk_ui and
        # pk_sidebar would never be stored, and nothing would say why.
        if self.cookie_domain:
            host = (urlsplit(self.public_url).hostname or "").lower()
            if host != self.cookie_domain and not host.endswith(f".{self.cookie_domain}"):
                raise ValueError(
                    "WORK_COOKIE_DOMAIN must be the host of WORK_PUBLIC_URL or a domain above it"
                )
        return self

    @model_validator(mode="after")
    def _check_oidc(self) -> Settings:
        if self.auth_mode == "oidc" and not (self.oidc_issuer and self.oidc_client_secret):
            raise ValueError(
                "WORK_OIDC_ISSUER and WORK_OIDC_CLIENT_SECRET are required "
                "unless WORK_AUTH_MODE=dev"
            )
        return self

    @model_validator(mode="after")
    def _check_knowledge_map(self) -> Settings:
        if self.knowledge_map_binding:
            if not self.knowledge_map_url.startswith(("http://", "https://")):
                raise ValueError(
                    "WORK_KNOWLEDGE_MAP_BINDING needs WORK_KNOWLEDGE_MAP_URL, an http(s) address"
                )
            if not is_internal_url(self.knowledge_map_url, self.mcp_internal_host_list):
                # The person's token goes to the map: only to a service of the installation.
                raise ValueError(
                    "WORK_KNOWLEDGE_MAP_URL must be an internal host: a container name without a "
                    "dot, or a host in WORK_MCP_INTERNAL_HOSTS"
                )
            if not self.knowledge_map_audience:
                raise ValueError("WORK_KNOWLEDGE_MAP_BINDING needs WORK_KNOWLEDGE_MAP_AUDIENCE")
        if (
            self.knowledge_map_timeout <= 0
            or self.knowledge_map_cache_seconds < 0
            or self.knowledge_map_failure_seconds < 0
            or self.knowledge_map_text_chars < 100
        ):
            raise ValueError("the WORK_KNOWLEDGE_MAP_* limits are out of range")
        return self

    @model_validator(mode="after")
    def _check_tls(self) -> Settings:
        if bool(self.tls_cert_file) != bool(self.tls_key_file):
            raise ValueError(
                "WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE go together: both for https, "
                "neither for plain HTTP"
            )
        return self

    @model_validator(mode="after")
    def _check_me(self) -> Settings:
        if self.me_allowlist_file and not self.oidc_issuer.startswith("https://"):
            raise ValueError(
                "WORK_ME_ALLOWLIST_FILE needs WORK_OIDC_ISSUER as an https URL: papaia Me's "
                "tokens are checked against the keys of that realm"
            )
        return self

    @model_validator(mode="after")
    def _check_lifecycle(self) -> Settings:
        if self.lifecycle_port and not (
            self.erasure_key_file and self.tls_files and self.lifecycle_client_ca_file
        ):
            raise ValueError(
                "WORK_LIFECYCLE_PORT needs WORK_ERASURE_KEY_FILE, WORK_TLS_CERT_FILE, "
                "WORK_TLS_KEY_FILE and WORK_LIFECYCLE_CLIENT_CA_FILE"
            )
        if self.lifecycle_port and self.lifecycle_port == self.listen_port:
            raise ValueError("WORK_LIFECYCLE_PORT must differ from WORK_LISTEN_PORT")
        return self

    @model_validator(mode="after")
    def _check_web_dev_url(self) -> Settings:
        # The document links Vite's modules by path: the page must come from Vite's address.
        origin = _origin(self.web_dev_url)
        if self.web_dev_url and (origin is None or origin != _origin(self.public_url)):
            raise ValueError(
                "WORK_WEB_DEV_URL must be the origin of WORK_PUBLIC_URL (people open Vite's dev "
                "server, which forwards documents and the API to work-bff)"
            )
        return self

    @property
    def text_class(self) -> str:
        """The class of what a person types."""
        return self.text_data_class or self.input_data_class or "internal"

    @property
    def file_class(self) -> str:
        """The class of uploaded files and tables."""
        return self.file_data_class or self.input_data_class or DATA_CLASSES[-1]

    @property
    def central_max_class(self) -> Literal["internal", "personal"]:
        """The highest class debug of all conversations shows."""
        return "personal" if self.traces_central_max_class.strip() == "personal" else "internal"

    @property
    def former_input_class(self) -> str:
        """The one class of what people put in, as it was before text and files had classes of
        their own; conversations without a stored class hold their content under it."""
        return self.input_data_class or DATA_CLASSES[-1]

    @property
    def tls_files(self) -> tuple[str, str] | None:
        """The certificate and the key of the TLS listener; None for plain HTTP."""
        if self.tls_cert_file and self.tls_key_file:
            return self.tls_cert_file, self.tls_key_file
        return None

    @property
    def model_allowlist(self) -> list[str]:
        return [m.strip() for m in self.models.split(",") if m.strip()]

    @property
    def session_cookie_name(self) -> str:
        # The __Host- prefix needs Secure; plain HTTP during development cannot carry it.
        return "__Host-work_session" if self.cookie_secure else "work_session"

    @property
    def login_cookie_name(self) -> str:
        return "__Host-work_login" if self.cookie_secure else "work_login"

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url}/auth/callback"

    @property
    def account_url(self) -> str | None:
        if self.auth_mode != "oidc":
            return None
        if self.oidc_account_url:
            return self.oidc_account_url
        if re.search(r"/realms/[^/]+$", self.oidc_issuer):
            return f"{self.oidc_issuer}/account"
        return None

    # --- Mail ---------------------------------------------------------------

    @property
    def mail_keys(self) -> list[str]:
        return [k.strip() for k in self.mail_credentials_key.split(",") if k.strip()]

    @property
    def mail_enabled(self) -> bool:
        return bool(self.mail_keys)

    @property
    def mail_outlook_enabled(self) -> bool:
        return self.mail_enabled and bool(
            self.mail_microsoft_client_id and self.mail_microsoft_client_secret
        )

    @property
    def mail_port_set(self) -> frozenset[int]:
        return frozenset(int(p) for p in self.mail_ports.split(",") if p.strip().isdigit())

    @property
    def mail_host_list(self) -> tuple[str, ...]:
        return tuple(h.strip().lower() for h in self.mail_hosts.split(",") if h.strip())

    @property
    def mail_oauth_cookie_name(self) -> str:
        return "__Host-work_mail_oauth" if self.cookie_secure else "work_mail_oauth"

    @property
    def microsoft_redirect_uri(self) -> str:
        return f"{self.public_url}/api/v1/mail/oauth/microsoft/callback"

    # --- MCP servers --------------------------------------------------------

    @property
    def dev_role_list(self) -> list[str]:
        return [r.strip() for r in self.dev_user_roles.split(",") if r.strip()]

    @property
    def mcp_keys(self) -> list[str]:
        return [k.strip() for k in self.mcp_credentials_key.split(",") if k.strip()]

    @property
    def mcp_internal_host_list(self) -> tuple[str, ...]:
        return tuple(h.strip().lower() for h in self.mcp_internal_hosts.split(",") if h.strip())

    @property
    def mcp_redirect_uri(self) -> str:
        return f"{self.public_url}/api/v1/mcp/oauth/callback"

    @property
    def mcp_client_metadata_url(self) -> str:
        return f"{self.public_url}/oauth/client-metadata.json"

    @property
    def mcp_oauth_cookie_name(self) -> str:
        return "__Host-work_mcp_oauth" if self.cookie_secure else "work_mcp_oauth"


def _origin(url: str) -> str | None:
    """`scheme://host[:port]` of an http(s) URL without path, query or user; None otherwise."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    host = parts.hostname.lower()
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
