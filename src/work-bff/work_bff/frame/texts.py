"""The frame's texts in German and English (`messages/frame.{de,en}.yaml`)."""

from __future__ import annotations

from functools import cache
from importlib.resources import files
from typing import Literal

import yaml

Lang = Literal["de", "en"]


@cache
def frame_texts(lang: Lang) -> dict[str, str]:
    raw = files("work_bff.frame").joinpath(f"messages/frame.{lang}.yaml").read_text("utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v for k, v in data.items()
    ):
        raise ValueError(f"frame.{lang}.yaml: expected a flat mapping of texts")
    return dict(data)
