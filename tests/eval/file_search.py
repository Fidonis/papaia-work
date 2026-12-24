"""How often the search in attached files finds the passage that answers a question.

The documents and questions of `file_search_questions.json` are put into a conversation of their
own in a fresh SQLite database, and every question goes through `search_files` as the workplace
runs it. A question counts as found at n when one of the first n passages comes from its file and
holds the expected words.

    cd src/work-bff
    uv run --frozen python ../../tests/eval/file_search.py
    uv run --frozen python ../../tests/eval/file_search.py --url http://localhost:4000 \
        --model papaia-embed

Without `--url` the files are searched by words only. With it, the vectors come from
`/v1/embeddings` there, as LiteLLM serves it (key in `WORK_EVAL_KEY`), and the result is given by
words alone and by words and meaning.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
from itertools import accumulate
from pathlib import Path
from typing import Any

import httpx

from work_bff.db import Conversation, Database, FileVectors, Message, MessageFile
from work_bff.files import passages, search

QUESTIONS = Path(__file__).with_name("file_search_questions.json")
AT = (1, 3, search.DEFAULT_HITS)
MARK = "eval"


def documents(data: dict[str, Any]) -> list[tuple[str, list[str]]]:
    found = [(d["name"], list(d["pages"])) for d in data["documents"]]
    long = data["long_document"]
    filler = long["filler"]
    pages = [
        long["facts"].get(str(n), " ".join(filler[(n + k) % len(filler)] for k in range(1 + n % 3)))
        for n in range(1, long["pages"] + 1)
    ]
    return [*found, (long["name"], pages)]


class Embedder:
    def __init__(self, url: str, model: str, key: str) -> None:
        self._model = model
        headers = {"x-papaia-data-class": "public"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._http = httpx.AsyncClient(base_url=url, headers=headers, timeout=300)

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 16):
            response = await self._http.post(
                "/v1/embeddings", json={"model": self._model, "input": texts[start : start + 16]}
            )
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors.extend(item["embedding"] for item in data)
        return vectors

    async def close(self) -> None:
        await self._http.aclose()


async def fill(db: Database, data: dict[str, Any], embed: Embedder | None) -> None:
    async with db.sessionmaker() as session, session.begin():
        session.add(Conversation(id="eval", owner="eval", title="eval"))
        session.add(Message(id="m", conversation_id="eval", position=0, role="user", content="?"))
        await session.flush()
        for number, (name, pages) in enumerate(documents(data)):
            text = "\n".join(pages)
            offsets = list(accumulate((len(p) + 1 for p in pages[:-1]), initial=0))
            offsets.append(len(text))
            file_id = f"f{number}"
            session.add(
                MessageFile(
                    id=file_id,
                    conversation_id="eval",
                    message_id="m",
                    position=number,
                    name=name,
                    media_type="application/pdf",
                    size=len(text),
                    pages=len(pages),
                    text=text,
                    text_chars=len(text),
                    data=b"",
                    page_offsets=offsets,
                    search_state="ready" if embed else "words",
                    search_model=MARK if embed else None,
                )
            )
            await session.flush()
            if embed:
                cut = passages.split(text, offsets)
                inputs = [f"{name}\n{text[p.start : p.end]}" for p in cut]
                vectors = await embed(inputs)
                session.add(
                    FileVectors(file_id=file_id, first=0, count=len(cut), data=search.pack(vectors))
                )


async def measure(
    db: Database, data: dict[str, Any], embed: Embedder | None
) -> dict[str, list[int | None]]:
    """Per kind of question, the place of the expected passage for each question, or None."""

    async def vector(query: str) -> tuple[list[float], str]:
        assert embed is not None
        return (await embed([query]))[0], MARK

    places: dict[str, list[int | None]] = {}
    for item in data["questions"]:
        answer = await search.find(
            db.sessionmaker,
            conversation_id="eval",
            owner="eval",
            asked=search.question({"query": item["question"]}),
            vectors=vector if embed else None,
        )
        place = next(
            (
                number
                for number, hit in enumerate(answer["results"], start=1)
                if hit["payload"]["file_name"] == item["file"] and item["expect"] in hit["text"]
            ),
            None,
        )
        places.setdefault(item["kind"], []).append(place)
    return places


def report(title: str, places: dict[str, list[int | None]]) -> None:
    print(title)
    everything = [p for of_kind in places.values() for p in of_kind]
    for kind, of_kind in [*places.items(), ("all", everything)]:
        rates = "  ".join(
            f"hit@{n} {sum(p is not None and p <= n for p in of_kind)}/{len(of_kind)}" for n in AT
        )
        print(f"  {kind:<12} {rates}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--url", help="a gateway that serves /v1/embeddings, such as LiteLLM")
    parser.add_argument("--model", default="papaia-embed")
    args = parser.parse_args()
    data = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    embed = None
    if args.url:
        embed = Embedder(args.url, args.model, os.environ.get("WORK_EVAL_KEY", ""))
    with tempfile.TemporaryDirectory() as folder:
        db = Database(f"sqlite+aiosqlite:///{Path(folder) / 'eval.db'}")
        try:
            await db.migrate()
            await fill(db, data, embed)
            report("by words", await measure(db, data, None))
            if embed:
                report(f"by words and meaning ({args.model})", await measure(db, data, embed))
        finally:
            await db.dispose()
            if embed:
                await embed.close()


if __name__ == "__main__":
    asyncio.run(main())
