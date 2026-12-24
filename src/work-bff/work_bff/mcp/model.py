"""Types shared by the MCP client, the catalogue and the engine."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

Mode = Literal["forward", "exchange", "oauth", "key", "none"]
MODES: tuple[Mode, ...] = ("forward", "exchange", "oauth", "key", "none")
# Modes that send the person's papaia token or identity: internal hosts only (W2 D18).
INTERNAL_ONLY: frozenset[str] = frozenset({"forward", "exchange"})

# Studio's data classes, lowest first (papaia.platform-services/1, DataClass).
DATA_CLASSES: tuple[str, ...] = (
    "public",
    "internal",
    "partner_contact",
    "personal",
    "employee",
    "confidential",
    "special",
    "professional_secret",
)


def class_rank(name: str | None) -> int:
    """Position of a data class; an unknown class counts as the highest."""
    try:
        return DATA_CLASSES.index(name or "")
    except ValueError:
        return len(DATA_CLASSES) - 1


class McpError(Exception):
    """A call to an MCP server failed. `code` is shown to people, translated."""

    def __init__(
        self, code: str, detail: str = "", status: int = 502, *, envelope: str = ""
    ) -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail
        self.status = status
        # The code of an `error.v1` envelope the server sent with its refusal, if any.
        self.envelope = envelope


class McpAuthRequired(McpError):
    """The server refused the token (401). `www_authenticate` may name its metadata."""

    def __init__(self, www_authenticate: str = "", *, envelope: str = "") -> None:
        super().__init__("auth_required", "the server refused the token", 401, envelope=envelope)
        self.www_authenticate = www_authenticate


@dataclass(frozen=True, slots=True)
class ServerInfo:
    protocol_version: str
    name: str = ""
    version: str = ""
    instructions: str = ""


@dataclass(frozen=True, slots=True)
class ToolInfo:
    name: str
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_wire(cls, data: dict[str, Any]) -> ToolInfo:
        annotations = data.get("annotations") if isinstance(data.get("annotations"), dict) else {}
        schema = data.get("inputSchema")
        output = data.get("outputSchema")
        title = data.get("title") or (annotations or {}).get("title") or ""
        return cls(
            name=str(data.get("name") or ""),
            title=str(title),
            description=str(data.get("description") or ""),
            input_schema=schema if isinstance(schema, dict) else {"type": "object"},
            output_schema=output if isinstance(output, dict) else None,
            annotations=dict(annotations or {}),
        )

    def wire(self) -> dict[str, Any]:
        """The definition as it is stored for review and fingerprinted."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "outputSchema": self.output_schema,
            "annotations": self.annotations,
        }

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.wire())

    @property
    def read_only_hint(self) -> bool | None:
        value = self.annotations.get("readOnlyHint")
        return value if isinstance(value, bool) else None


def fingerprint(definition: dict[str, Any]) -> str:
    """Hash over name, title, description, schemas and annotations (W1 §7.2)."""
    canonical = json.dumps(definition, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _link(item: dict[str, Any]) -> str:
    """A `resource_link` as one line of text: its name and its URI, never followed."""
    name, uri = (
        "".join(c for c in str(item.get(key) or "") if c.isprintable()).strip()[:2000]
        for key in ("name", "uri")
    )
    return f"[{name}: {uri}]" if name and uri else f"[{name or uri or 'link'}]"


@dataclass(frozen=True, slots=True)
class ToolResult:
    content: list[dict[str, Any]]
    structured: dict[str, Any] | None = None
    is_error: bool = False
    data_class: str | None = None

    def text(self, limit: int) -> str:
        """The result as text for the model, cut at `limit` characters."""
        parts: list[str] = []
        for item in self.content:
            kind = item.get("type")
            if kind == "text":
                parts.append(str(item.get("text") or ""))
            elif kind == "resource":
                resource = item.get("resource")
                resource = resource if isinstance(resource, dict) else {}
                if "text" in resource:
                    parts.append(str(resource.get("text") or ""))
                else:
                    parts.append(f"[{resource.get('uri') or 'resource'}]")
            elif kind == "resource_link":
                parts.append(_link(item))
            elif kind in ("image", "audio"):
                parts.append(f"[{kind}: {item.get('mimeType', '')}]")
        if not any(p.strip() for p in parts) and self.structured is not None:
            parts.append(json.dumps(self.structured, ensure_ascii=False))
        text = "\n".join(parts).strip()
        if len(text) > limit:
            text = text[:limit] + "\n[…]"
        return text
