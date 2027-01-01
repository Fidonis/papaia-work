"""Models through LiteLLM's chat completions and audio API, with the module's own key.

Every model request names its data class in the header `x-papaia-data-class`, exactly once
(`engine/classes.py`). The core's model gateway refuses a request above the class of its route
before any model sees it; its code comes in the response header `x-papaia-error-code` and in
the body (`error.provider_specific_fields.error.code`), and only that code tells the refusals
apart, never the status or the words of the message. Those words may repeat what was sent: with a
receiver of traces (`quiet_errors`) neither an `LLMError` nor the log holds them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Collection, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from work_bff.correlation import add_correlation_header
from work_bff.engine import names
from work_bff.engine.classes import HEADER, checked

logger = logging.getLogger(__name__)

# Modes of LiteLLM's model info that can hold a conversation. Embedding, audio and
# image routes are not offered.
_CHAT_MODES = frozenset({"chat", "completion", "responses"})
# The gateway's own refusals of a request by its data class (papaia ADR 0031), kept as the
# internal codes of the same name.
GATEWAY_CODES = frozenset({"class_exceeded", "invalid_data_class", "route_class_unknown"})
_ERROR_HEADER = "x-papaia-error-code"
# Seconds before a gateway that serves the model list but refuses its information is asked for
# that again. The core never opens it to the key of the workplace, and its gateway writes an
# audit row for each refusal. A restart asks at once.
_INFO_PAUSE = 24 * 3600.0
# Seconds for one speech request: an engine without a GPU reads slower than a person listens.
_SPEECH_TIMEOUT = httpx.Timeout(300.0, connect=10.0)


class LLMError(Exception):
    def __init__(self, code: str, detail: str = "", status: int | None = None) -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail
        self.status = status


@dataclass(frozen=True, slots=True)
class Chunk:
    content: str = ""
    reasoning: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    # Pieces of tool calls as the stream sends them: index, id, name and argument text.
    tool_calls: tuple[dict[str, Any], ...] = ()
    finish_reason: str | None = None


class LLMClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout: float,
        allowlist: list[str],
        default_model: str,
        cache_seconds: int,
        transport: httpx.AsyncBaseTransport | None = None,
        not_chat: tuple[str, ...] = (),
        names_file: str = "",
        quiet_errors: bool = False,
    ) -> None:
        self._quiet = quiet_errors
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=10.0),
            transport=transport,
            event_hooks={"request": [add_correlation_header]},
        )
        self._allowlist = allowlist
        self._default = default_model
        self._cache_seconds = cache_seconds
        self._models: list[str] | None = None
        self._models_at = 0.0
        self._ask_info_at = 0.0
        # Models LiteLLM marks as not supporting tools; unknown models may use them.
        self._no_tools: set[str] = set()
        # Models LiteLLM marks as seeing pictures; unknown models get none.
        self._vision: set[str] = set()
        # Every model the key lists, embedding models too.
        self._listed: set[str] = set()
        # Listed, but never offered for conversations: a route need not say what it is.
        self._not_chat = frozenset(not_chat)
        # The models the deployments of each alias name, as far as the gateway says.
        self._behind: dict[str, str] = {}
        # The file of the core that names them (`engine/names.py`), what it said when it could
        # last be read, and alias to shown name.
        self._names_file = names_file
        self._named: dict[str, names.Behind] = {}
        self._shown: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _words(self, body: str) -> str:
        """What the service said of an error, unless that is to be kept nowhere."""
        return "" if self._quiet else _error_message(body)

    # --- models ---------------------------------------------------------------

    async def models(self) -> list[str]:
        """Model ids offered in the workplace, in a stable order."""
        if self._models is not None and time.monotonic() - self._models_at < self._cache_seconds:
            return self._models
        async with self._lock:
            if (
                self._models is not None
                and time.monotonic() - self._models_at < self._cache_seconds
            ):
                return self._models
            available = [m for m in await self._fetch_models() if m not in self._not_chat]
            if self._allowlist:
                allowed = set(available)
                models = [m for m in self._allowlist if m in allowed]
            else:
                models = available
            self._name(models)
            self._models = models
            self._models_at = time.monotonic()
            return models

    def _name(self, offered: list[str]) -> None:
        """Take over what the core's file says of the aliases. Where it names one, that counts;
        else what the gateway said, whose names carry a provider prefix (`provider/name`). A
        file that is read replaces what it said before, so an alias it leaves out is unnamed
        again; while it cannot be read, its last content stays."""
        known = names.read(self._names_file)
        if known is not None:
            self._named = known
        leading = {
            alias: tuple(sorted({m.split("/", 1)[-1] for m in found.split(",")}))
            for alias, found in self._behind.items()
        }
        leading |= {alias: entry.models for alias, entry in self._named.items()}
        self._vision |= {alias for alias, entry in self._named.items() if entry.vision}
        self._shown = names.shown(offered, leading)

    async def shown(self) -> dict[str, str]:
        """Alias to the name of the model behind it, where that is known."""
        await self.models()
        return self._shown

    async def shown_name(self, model: str) -> str:
        """The name persons read for a model: the one behind an alias, else its own."""
        return (await self.shown()).get(model, model)

    async def supports_tools(self, model: str) -> bool:
        await self.models()
        return model not in self._no_tools

    async def no_tools(self) -> list[str]:
        models = await self.models()
        return [m for m in models if m in self._no_tools]

    async def vision(self, model: str) -> bool:
        await self.models()
        return model in self._vision

    async def seeing(self) -> list[str]:
        models = await self.models()
        return [m for m in models if m in self._vision]

    @property
    def configured(self) -> Collection[str]:
        """Every alias the key listed when the gateway was last asked, whatever its mode."""
        return self._listed

    async def has_model(self, alias: str) -> bool:
        """Whether the key lists `alias`, whatever its mode."""
        await self.models()
        return alias in self._listed

    async def model_behind(self, alias: str) -> str:
        """The model or models `alias` leads to, empty where neither the core's file nor the
        gateway said."""
        await self.models()
        named = self._named.get(alias)
        return ",".join(named.models) if named else self._behind.get(alias, "")

    async def default_model(self) -> str | None:
        models = await self.models()
        if self._default and self._default in models:
            return self._default
        return models[0] if models else None

    async def _fetch_models(self) -> list[str]:
        # /v1/model/info knows each model's mode; /v1/models only the ids.
        try:
            info_refused = False
            if time.monotonic() >= self._ask_info_at:
                response = await self._http.get("/v1/model/info")
                info_refused = response.status_code in (401, 403)
            else:
                response = None
            if response is not None and response.status_code == 200:
                ids: list[str] = []
                no_tools: set[str] = set()
                # A request may go to any deployment of an alias: all of them must see.
                seeing: set[str] = set()
                blind: set[str] = set()
                for entry in response.json().get("data", []):
                    name = entry.get("model_name")
                    info = entry.get("model_info") or {}
                    mode = info.get("mode")
                    if name and (mode is None or mode in _CHAT_MODES):
                        (seeing if info.get("supports_vision") is True else blind).add(str(name))
                    if name and (mode is None or mode in _CHAT_MODES) and name not in ids:
                        ids.append(str(name))
                        if info.get("supports_function_calling") is False:
                            no_tools.add(str(name))
                self._no_tools = no_tools
                self._vision = seeing - blind
                self._listed = {
                    str(entry["model_name"])
                    for entry in response.json().get("data", [])
                    if entry.get("model_name")
                }
                behind: dict[str, set[str]] = {}
                for entry in response.json().get("data", []):
                    model = (entry.get("litellm_params") or {}).get("model")
                    if entry.get("model_name") and model:
                        behind.setdefault(str(entry["model_name"]), set()).add(str(model))
                self._behind = {name: ",".join(sorted(found)) for name, found in behind.items()}
                return ids
            # Without the model information no model is known to see pictures.
            self._vision = set()
            response = await self._http.get("/v1/models")
            response.raise_for_status()
            listed = _unique(str(m["id"]) for m in response.json().get("data", []) if m.get("id"))
            self._listed = set(listed)
            if info_refused:
                # The key is good, only this route is closed to it.
                self._ask_info_at = time.monotonic() + _INFO_PAUSE
            return listed
        except httpx.HTTPStatusError as exc:
            raise LLMError("model_error", "model list refused", exc.response.status_code) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError("model_unreachable", str(exc)) from exc

    # --- embeddings -----------------------------------------------------------

    async def embed(
        self, *, model: str, texts: list[str], user: str, data_class: str
    ) -> list[list[float]]:
        """One vector per text, in their order. `data_class` as in `stream_chat`."""
        try:
            response = await self._http.post(
                "/v1/embeddings",
                json={"model": model, "input": texts, "user": user},
                headers={HEADER: checked(data_class)},
            )
        except httpx.TimeoutException as exc:
            raise LLMError("model_timeout", str(exc)) from exc
        except httpx.HTTPError as exc:
            raise LLMError("model_unreachable", str(exc)) from exc
        if response.status_code != 200:
            body = response.text[:2000]
            code = _gateway_code(response.headers.get(_ERROR_HEADER), body)
            raise LLMError(code or "model_error", self._words(body), response.status_code)
        try:
            data = sorted(response.json()["data"], key=lambda item: item.get("index", 0))
            vectors = [[float(x) for x in item["embedding"]] for item in data]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LLMError("model_error", "unreadable embeddings") from exc
        if len(vectors) != len(texts) or len({len(v) for v in vectors}) != 1 or not vectors[0]:
            raise LLMError("model_error", "unexpected number or size of embeddings")
        return vectors

    # --- speech ---------------------------------------------------------------

    async def transcribe(
        self, *, model: str, audio: bytes, media_type: str, filename: str, data_class: str
    ) -> str:
        """The text of a recording. The language is left to the engine to recognise."""
        response = await self._speech(
            "/v1/audio/transcriptions",
            data_class,
            data={"model": model},
            files={"file": (filename, audio, media_type)},
        )
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError("model_error", "", response.status_code) from exc
        if not isinstance(text, str):
            raise LLMError("model_error", "", response.status_code)
        return text

    async def speak(self, *, model: str, text: str, voice: str, data_class: str) -> bytes:
        """`text` read in `voice`, as MP3."""
        response = await self._speech(
            "/v1/audio/speech",
            data_class,
            json={"model": model, "input": text, "voice": voice, "response_format": "mp3"},
        )
        if not response.content:
            raise LLMError("model_empty", "", response.status_code)
        return response.content

    async def _speech(self, path: str, data_class: str, **body: Any) -> httpx.Response:
        """A speech request. Neither what is sent nor an error body is logged or kept in the
        error: an engine may repeat what it was sent."""
        headers = {HEADER: checked(data_class)}
        try:
            response = await self._http.post(path, headers=headers, timeout=_SPEECH_TIMEOUT, **body)
        except httpx.TimeoutException as exc:
            raise LLMError("model_timeout", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise LLMError("model_unreachable", type(exc).__name__) from exc
        if response.status_code != 200:
            code = _gateway_code(response.headers.get(_ERROR_HEADER), response.text)
            logger.warning("speech call refused: %s %s", response.status_code, code or "")
            raise LLMError(code or "model_error", "", response.status_code)
        return response

    # --- chat -----------------------------------------------------------------

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        user: str,
        data_class: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        memory: Mapping[str, str] | None = None,
    ) -> AsyncIterator[Chunk]:
        """Streams one answer. `data_class` is the class of everything the request carries; it
        goes into the header `x-papaia-data-class`, never into the body. `memory`: the headers
        of `engine/memory.py`, for a request of a conversation."""
        headers = {**(memory or {}), HEADER: checked(data_class)}
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "user": user,
        }
        if tools:
            payload["tools"] = tools
            if tool_choice:
                payload["tool_choice"] = tool_choice
        try:
            async with self._http.stream(
                "POST", "/v1/chat/completions", json=payload, headers=headers
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")[:2000]
                    code = _gateway_code(response.headers.get(_ERROR_HEADER), body)
                    logger.warning(
                        "model call refused: %s %s %s",
                        response.status_code,
                        code or "",
                        "" if self._quiet else body[:500],
                    )
                    raise LLMError(code or "model_error", self._words(body), response.status_code)
                async for line in response.aiter_lines():
                    chunk = _parse_line(line, quiet=self._quiet)
                    if chunk is _DONE:
                        break
                    if isinstance(chunk, Chunk):
                        yield chunk
        except httpx.TimeoutException as exc:
            raise LLMError("model_timeout", str(exc)) from exc
        except httpx.HTTPError as exc:
            raise LLMError("model_unreachable", str(exc)) from exc


_DONE = object()


def _parse_line(line: str, *, quiet: bool = False) -> Chunk | object | None:
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if not data:
        return None
    if data == "[DONE]":
        return _DONE
    try:
        event = json.loads(data)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    if "error" in event:
        error = event["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        code = _body_code(event)
        raise LLMError(code or "model_error", "" if quiet else str(message or "error in stream"))
    content = reasoning = ""
    calls: list[dict[str, Any]] = []
    finish: str | None = None
    for choice in event.get("choices") or []:
        delta = choice.get("delta") or {}
        content += delta.get("content") or ""
        reasoning += delta.get("reasoning_content") or delta.get("reasoning") or ""
        for call in delta.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            calls.append(
                {
                    "index": int(call.get("index") or 0),
                    "id": call.get("id"),
                    "name": function.get("name"),
                    "arguments": function.get("arguments") or "",
                }
            )
        finish = choice.get("finish_reason") or finish
    usage = event.get("usage") or {}
    if not (content or reasoning or usage or calls or finish):
        return None
    return Chunk(
        content=content,
        reasoning=reasoning,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        tool_calls=tuple(calls),
        finish_reason=finish,
    )


def _gateway_code(header: str | None, body: str) -> str | None:
    """The gateway's refusal code of a failed call: the response header first, then the body."""
    if header is not None and header.strip() in GATEWAY_CODES:
        return header.strip()
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return _body_code(data)


def _body_code(data: Any) -> str | None:
    """The refusal code in an error body: where the pinned LiteLLM keeps the hook's code
    (`error.provider_specific_fields.error.code`), `error.code` itself, or the hook's own body
    under `detail`."""
    if not isinstance(data, Mapping):
        return None
    candidates: list[Any] = []
    error = data.get("error")
    if isinstance(error, Mapping):
        fields = error.get("provider_specific_fields")
        inner = fields.get("error") if isinstance(fields, Mapping) else None
        if isinstance(inner, Mapping):
            candidates.append(inner.get("code"))
        candidates.append(error.get("code"))
    detail = data.get("detail")
    inner = detail.get("error") if isinstance(detail, Mapping) else None
    if isinstance(inner, Mapping):
        candidates.append(inner.get("code"))
    return next((c for c in candidates if isinstance(c, str) and c in GATEWAY_CODES), None)


def _error_message(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return body


def _unique(values: Any) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen
