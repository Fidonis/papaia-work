"""Measures the automatic choice of tool servers on the fixed set of questions (set.json).

Two methods are compared:

- search: a word search of the question over titles, descriptions and tool names, without a
  model. It is the yardstick, not part of the product.
- model: the request and the reading of the reply the workplace uses (work_bff.mcp.choice),
  sent to a model behind a LiteLLM gateway. Only with --model.

From src/work-bff:

    uv run --frozen python ../../scripts/tool-choice/measure.py
    LITELLM_API_KEY=... uv run --frozen python ../../scripts/tool-choice/measure.py \
        --url http://localhost:4000 --model <model>

With --texts FILE (a JSON object of server key to text) the model reads those texts instead of
the titles, descriptions and tool names, as it does with the knowledge map bound; --text-chars
is the cut of such a text (WORK_KNOWLEDGE_MAP_TEXT_CHARS). The word search is not affected.

A question counts as found when every expected server is chosen, as exact when nothing else is
chosen beside them. A question that needs no tool counts when none is chosen.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import math
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from work_bff.engine.llm import LLMClient, LLMError
from work_bff.mcp import choice

SET = Path(__file__).with_name("set.json")
# Words that say nothing about where an answer is found.
_STOP = frozenset(
    "aber alle als am an auf aus bei bin bis das dass dem den der des die diese dieser ein "
    "eine einem einen einer es für gibt hat habe haben ich ihr im in ist kann mal man mein "
    "meine mir mit nach nicht noch oder sind so über um und uns unser vom von vor was wann "
    "wer wie wir wo zu zum zur are any does the there what which with".split()
)


@dataclass(frozen=True)
class Result:
    picks: list[str]
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


def load(path: Path = SET) -> tuple[list[choice.Candidate], list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    candidates = [
        choice.Candidate(s["key"], s["key"], s["title"], s["description"], tuple(s["tools"]))
        for s in data["servers"]
    ]
    return candidates, data["questions"]


def _words(text: str) -> set[str]:
    found = re.findall(r"[a-zäöüß]+", text.casefold().replace("_", " "))
    return {w for w in found if len(w) > 2 and w not in _STOP}


def _alike(a: str, b: str) -> bool:
    stem = min(len(a), len(b), 5)
    return a[:stem] == b[:stem]


def search(candidates: list[choice.Candidate], questions: list[str]) -> list[str]:
    """Servers by the rarity of the words they share with the last question (and, when it
    shares none, the one before), the best first."""
    texts = {
        c.server_id: _words(f"{c.title} {c.description} {' '.join(c.tools)}") for c in candidates
    }

    def scores(question: str) -> dict[str, float]:
        total = dict.fromkeys(texts, 0.0)
        for word in _words(question):
            having = [k for k, words in texts.items() if any(_alike(word, w) for w in words)]
            for key in having:
                total[key] += math.log(len(texts) / len(having))
        return total

    for question in reversed(questions):
        total = scores(question)
        best = max(total.values(), default=0.0)
        if best > 0:
            ranked = sorted(total, key=lambda k: -total[k])
            return [k for k in ranked if total[k] >= 0.6 * best][: choice.MAX_PICKS]
    return []


async def by_search(
    candidates: list[choice.Candidate], questions: list[str], locale: str
) -> Result:
    started = time.perf_counter()
    picks = search(candidates, questions)
    return Result(picks, time.perf_counter() - started)


def by_model(
    llm: LLMClient, model: str, text_chars: int = 4000
) -> Callable[..., Awaitable[Result]]:
    async def run(candidates: list[choice.Candidate], questions: list[str], locale: str) -> Result:
        reply: list[str] = []
        prompt = completion = 0
        started = time.perf_counter()
        try:
            async with asyncio.timeout(choice.SECONDS):
                async for chunk in llm.stream_chat(
                    model=model,
                    messages=choice.request(candidates, questions, locale, text_chars=text_chars),
                    user="tool-choice-measurement",
                    data_class="internal",
                ):
                    reply.append(chunk.content)
                    prompt = chunk.prompt_tokens or prompt
                    completion = chunk.completion_tokens or completion
        except (TimeoutError, LLMError) as exc:
            # As in the workplace: no choice for this question.
            print(f"  no reply: {type(exc).__name__} {exc}")
            reply = []
        picks = choice.read("".join(reply), candidates) or []
        return Result(picks[: choice.MAX_PICKS], time.perf_counter() - started, prompt, completion)

    return run


async def measure(
    method: Callable[..., Awaitable[Result]],
    candidates: list[choice.Candidate],
    questions: list[dict[str, Any]],
) -> dict[str, Any]:
    needing = found = exact = plain = left_alone = 0
    results: list[Result] = []
    missed: list[str] = []
    for item in questions:
        asked = [*item.get("earlier", []), item["question"]]
        result = await method(candidates, asked, item.get("locale", "de"))
        results.append(result)
        expected, picks = set(item["expected"]), set(result.picks)
        if expected:
            needing += 1
            found += expected <= picks
            exact += expected == picks
            hit = expected <= picks
        else:
            plain += 1
            left_alone += not picks
            hit = not picks
        if not hit:
            missed.append(f"{item['question']} -> {sorted(picks)}")
    mean = len(results) or 1
    return {
        "found": f"{found}/{needing}",
        "exact": f"{exact}/{needing}",
        "no tool": f"{left_alone}/{plain}",
        "seconds": sum(r.seconds for r in results) / mean,
        "slowest": max((r.seconds for r in results), default=0.0),
        "prompt tokens": sum(r.prompt_tokens for r in results) / mean,
        "completion tokens": sum(r.completion_tokens for r in results) / mean,
        "missed": missed,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--url", default=os.environ.get("LITELLM_URL", "http://localhost:4000"))
    parser.add_argument("--model", help="measure the choice by this model as well")
    parser.add_argument("--texts", type=Path, help="JSON of server key to the map's text")
    parser.add_argument("--text-chars", type=int, default=4000, help="cut of such a text")
    args = parser.parse_args()

    candidates, questions = load()
    mapped = json.loads(args.texts.read_text(encoding="utf-8")) if args.texts else {}
    model_candidates = [dataclasses.replace(c, text=mapped.get(c.key)) for c in candidates]
    size = len(
        json.dumps(
            choice.request(model_candidates, ["?"], "de", text_chars=args.text_chars),
            ensure_ascii=False,
        )
    )
    print(
        f"{len(candidates)} servers, {sum(len(c.tools) for c in candidates)} tools, "
        f"{len(questions)} questions; the request of the choice has about {size} characters"
    )
    methods: dict[str, Callable[..., Awaitable[Result]]] = {"search": by_search}
    llm = None
    if args.model:
        llm = LLMClient(
            base_url=args.url,
            api_key=os.environ.get("LITELLM_API_KEY", ""),
            timeout=choice.SECONDS,
            allowlist=[],
            default_model=args.model,
            cache_seconds=0,
        )
        methods[f"model {args.model}"] = by_model(llm, args.model, args.text_chars)
    for name, method in methods.items():
        report = await measure(
            method, model_candidates if "model" in name else candidates, questions
        )
        missed = report.pop("missed")
        print(f"\n{name}")
        for key, value in report.items():
            print(f"  {key}: {value:.3f}" if isinstance(value, float) else f"  {key}: {value}")
        for line in missed:
            print(f"  missed: {line}")
    if llm is not None:
        await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
