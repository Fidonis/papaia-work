"""The models behind the core's aliases, from the file the core writes (`WORK_MODEL_NAMES_FILE`).

A request names an alias (`papaia-chat`); a person reads the name of the model that answers. The
module key may not ask the gateway for it: `/v1/model/info` answers 403 to it, since that route
also returns the addresses of the model servers. So the core renders `model-names.json` beside
the platform catalogue (Fidonis/papaia, `docs/model-gateway.md`, "Names persons read"):

    {"format": "papaia.model-names/1",
     "models": {"papaia-chat": {"models": ["qwen2.5-7b-instruct-q4"], "vision": false}}}

A missing file is normal (an older core, or work-bff on its own). One that cannot be read is
logged and counts as missing: names are for display and never stop a conversation. While it is
missing, what was last read stays (`engine/llm.py`).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

FORMAT = "papaia.model-names/1"
MAX_BYTES = 256 * 1024
# The names the core gives by purpose. Every other name of the gateway is a model's own.
ALIAS_PREFIX = "papaia-"


@dataclass(frozen=True)
class Behind:
    """What an alias leads to."""

    models: tuple[str, ...]
    vision: bool = False


def read(path: str) -> dict[str, Behind] | None:
    """The entries of the file; None without a file or for one that cannot be read."""
    if not path:
        return None
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("too large")
        document = json.loads(data)
        if not isinstance(document, dict) or document.get("format") != FORMAT:
            raise ValueError("another format")
        entries = document.get("models")
        if not isinstance(entries, dict):
            raise ValueError("no models")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("the model names of the core cannot be read: %s", type(exc).__name__)
        return None
    found: dict[str, Behind] = {}
    for alias, entry in entries.items():
        models = entry.get("models") if isinstance(entry, dict) else None
        if not isinstance(models, list) or not models:
            continue
        if not all(isinstance(m, str) and m.strip() and m.isprintable() for m in models):
            continue
        found[alias] = Behind(tuple(models), entry.get("vision") is True)
    return found


def shown(offered: Iterable[str], behind: Mapping[str, tuple[str, ...]]) -> dict[str, str]:
    """Alias to the name persons read, for the offered aliases with exactly one model behind
    them. Where two offered models would read the same, the alias follows in brackets."""
    offered = list(offered)
    names = {
        model: behind[model][0]
        for model in offered
        if model.startswith(ALIAS_PREFIX) and len(behind.get(model, ())) == 1
    }
    labels = [names.get(model, model) for model in offered]
    return {
        model: f"{name} ({model})" if labels.count(name) > 1 else name
        for model, name in names.items()
    }
