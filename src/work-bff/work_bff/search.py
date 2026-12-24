"""Search over the person's own conversations (concept §15).

Every term of a query has to occur somewhere in a conversation, in its title or in a message,
as a part of a word or a number (without regard to case) or, for words, as a German or English
word form. Conversations of an analysis or a mailbox are not searched, as the list leaves them
out: they are reached, and their places are found, through those. Matches are ordered like the
list, newest first.

PostgreSQL finds word forms in `messages.search_vector` and parts of words in the content. The
ids of the person's conversations are read first, newest first, and then checked term by term:
the newest `NEWEST` of them, which fill a page when the terms are common, and only then all
older ones. Of the older ones, a term that was rare among the newest is first looked up in the
GIN indexes of the search migration; where few messages hold it, only their conversations are
checked. While many are left, the word forms of a term are taken from the word index too,
which holds everybody's messages and is given up beyond `WORD_ROWS` of them. Testing rows reads
the person's messages only, never matches the text of somebody else's against a pattern, and is
shared between PostgreSQL's parallel workers. SQLite (development) finds parts of words only.

Search terms are what a person types: they arrive in a request body and reach the database as
bound values only (`Database` hides those in its errors). They never go into a log line, an error
detail or a metric.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Label,
    String,
    any_,
    bindparam,
    case,
    false,
    func,
    literal_column,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from work_bff import paging
from work_bff.db import SEARCH_TEXT_CHARS, Conversation, Message, as_utc, listed_filter

QUERY_MAX_CHARS = 200
MAX_TERMS = 8
# The newest conversations, checked before the older ones: enough to fill a page where the
# terms are common.
NEWEST = 500
# A term that more than this share of them holds is common: the indexes are not asked for it.
COMMON_SHARE = 0.01
# A term with fewer matching messages (of everybody) than this narrows the search from the
# indexes.
RARE_ROWS = 5000
# Asked of the indexes at most: an answer that a term is common costs time and narrows nothing.
PROBES = 2
# Messages of the installation that the word index may name for a term; beyond it, testing the
# person's own rows is the cheaper way.
WORD_ROWS = 200_000
# A message that matches only in another word form is read for that place in pieces of this
# size, so that the usual case reads only the first.
HEADLINE_CHARS = 20_000
SNIPPET_BEFORE = 60
SNIPPET_AFTER = 140

# Punctuation around a term: a quoted phrase or the end of a sentence is not part of a word.
_AROUND = "\"'()[]{},;:!?.\u201a\u201c\u201d\u201e\u2018\u2019\u00ab\u00bb"
# Letters, joined by hyphens or apostrophes: only such terms have word forms. Numbers, addresses
# and codes are found as they are written.
# For the search's transaction only. Matching text costs far more than PostgreSQL assumes, so
# it would read a large history with one process.
_SETTINGS = (
    # A generic plan, which PostgreSQL may take for a repeated statement, knows nothing about
    # the term or how many conversations are asked for.
    "SET LOCAL plan_cache_mode = force_custom_plan",
    "SET LOCAL parallel_setup_cost = 0",
    "SET LOCAL parallel_tuple_cost = 0",
)
_WORD = re.compile(r"[^\W\d_]+(?:[-'\u2019][^\W\d_]+)*")
# Three letters or digits in a row: without them the trigram index cannot narrow a term such as
# "C++", and asking it reads every message.
_INDEXED = re.compile(r"[^\W_]{3}")
_MARK_START, _MARK_STOP = "\x02", "\x03"
_HEADLINE_OPTIONS = f"StartSel={_MARK_START}, StopSel={_MARK_STOP}, MaxWords=30, MinWords=15"
_VECTOR: ColumnElement[str] = literal_column("messages.search_vector")


@dataclass(frozen=True, slots=True)
class Part:
    """A piece of the snippet; `match`: it is one of the matching places. Plain text."""

    text: str
    match: bool = False


@dataclass(frozen=True, slots=True)
class Hit:
    conversation: Conversation
    message_id: str | None  # None: the title alone matches
    role: Literal["user", "assistant"] | None
    snippet: tuple[Part, ...]


@dataclass(frozen=True, slots=True)
class _Term:
    text: str
    words: bool  # PostgreSQL: it also matches other forms of the word


def parse_terms(query: str) -> list[str]:
    """The terms of a query: separated by spaces, punctuation around them taken off, each once
    (without regard to case), at most `MAX_TERMS`."""
    cleaned = "".join(" " if unicodedata.category(c) in ("Cc", "Cs") else c for c in query)
    terms: dict[str, str] = {}
    for piece in cleaned.split():
        term = piece.strip(_AROUND)
        if term:
            terms.setdefault(term.casefold(), term)
    return list(terms.values())[:MAX_TERMS]


async def search(
    db: AsyncSession,
    owner: str,
    query: str,
    *,
    limit: int,
    after: paging.Position | None = None,
) -> tuple[list[Hit], paging.Position | None]:
    """A page of the person's conversations that match, newest first, and where the next one
    starts (None: there is none). `db` must not be in a transaction."""
    words = parse_terms(query)
    if not words:
        return [], None
    postgresql = db.get_bind().dialect.name == "postgresql"
    async with db.begin():
        if postgresql:
            for setting in _SETTINGS:
                await db.execute(text(setting))
            terms = await _with_word_forms(db, words)
        else:
            terms = [_Term(word, False) for word in words]
        listed = select(Conversation.id).where(*listed_filter(owner))
        if after is not None:
            listed = listed.where(
                paging.after(
                    Conversation.updated_at, Conversation.id, after.at, after.id, descending=True
                )
            )
        candidates = list(
            await db.scalars(
                listed.order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            )
        )
        recent, older = candidates[:NEWEST], candidates[NEWEST:]
        # Every term on all of the newest, which also shows how common each is.
        newest = {term: await _holding(db, recent, term, postgresql) for term in terms}
        found = [ident for ident in recent if all(ident in holds for holds in newest.values())]
        if older and len(found) <= limit:
            found += await _older(db, owner, older, newest, postgresql)

        page: list[Conversation] = []
        if found:
            rows = await db.scalars(select(Conversation).where(Conversation.id.in_(found[:limit])))
            by_id = {row.id: row for row in rows}
            page = [by_id[ident] for ident in found[:limit] if ident in by_id]
        hits = await _places(db, page, terms, postgresql)
    following = None
    if len(found) > limit and page:
        following = paging.Position(page[-1].id, as_utc(page[-1].updated_at))
    return hits, following


async def _older(
    db: AsyncSession,
    owner: str,
    ids: list[str],
    newest: dict[_Term, set[str]],
    postgresql: bool,
) -> list[str]:
    """Those of the older conversations `ids` that hold every term, in their order. `newest`:
    of each term the newest conversations that hold it."""
    # The rarest first: each term reads only what those before it left.
    terms = sorted(newest, key=lambda term: len(newest[term]))
    if postgresql:
        rare = [term for term in terms if len(newest[term]) <= NEWEST * COMMON_SHARE]
        narrowed = await _narrowed(db, owner, rare)
        if narrowed is not None:
            ids = [ident for ident in ids if ident in narrowed]
    for term in terms:
        if not ids:
            break
        # The index costs what the installation holds: only worth it while many are left.
        worded = None
        if term.words and len(ids) > NEWEST:
            worded = await _of_word_form(db, term)
        holding = await _holding(db, ids, term, postgresql, worded)
        ids = [ident for ident in ids if ident in holding]
    return ids


def _among(
    column: InstrumentedAttribute[str], ids: list[str], postgresql: bool
) -> ColumnElement[bool]:
    if not postgresql:
        return column.in_(ids)
    # One array parameter, however many ids.
    return column == any_(bindparam(None, ids, ARRAY(String)))


async def _of_word_form(db: AsyncSession, term: _Term) -> set[str] | None:
    """The conversations, of anybody, with a message that holds a form of the word, from the
    word index; None when more than `WORD_ROWS` messages do. The vectors are larger than the
    texts and stored apart from their rows, so testing many rows takes long. Only used to pick
    among the person's own conversations."""
    await db.execute(text("SET LOCAL enable_seqscan = off"))
    rows = list(
        await db.scalars(
            select(Message.conversation_id)
            .where(_VECTOR.op("@@")(_query(term.text)))
            .limit(WORD_ROWS)
        )
    )
    await db.execute(text("SET LOCAL enable_seqscan = on"))
    return None if len(rows) >= WORD_ROWS else set(rows)


async def _holding(
    db: AsyncSession,
    ids: list[str],
    term: _Term,
    postgresql: bool,
    worded: set[str] | None = None,
) -> set[str]:
    """Those of `ids` whose title or one of whose messages holds `term`. `worded`: what the word
    index gave for it; None: word forms are looked for in the rows."""
    holding = set() if worded is None else worded.intersection(ids)
    rest = [ident for ident in ids if ident not in holding]
    if not rest:
        return holding
    contains = _contains(Message.content, term.text, postgresql, indexed=False)
    holding |= await _matching(db, rest, contains, postgresql)
    holding.update(
        await db.scalars(
            select(Conversation.id).where(
                _among(Conversation.id, rest, postgresql), _title_matches(term, postgresql)
            )
        )
    )
    if worded is None and term.words:
        # Only where the text itself does not have it: the vectors are the slower to read.
        rest = [ident for ident in rest if ident not in holding]
        holding |= await _matching(db, rest, _VECTOR.op("@@")(_query(term.text)), postgresql)
    return holding


async def _matching(
    db: AsyncSession, ids: list[str], condition: ColumnElement[bool], postgresql: bool
) -> set[str]:
    """Those of `ids` with a message that meets `condition`."""
    if not ids:
        return set()
    among = _among(Message.conversation_id, ids, postgresql)
    # CASE: the text of a message of somebody else is never matched, whatever order PostgreSQL
    # would take the conditions in. In WHERE, the parallel workers match the text.
    matches = case((among, condition), else_=false())
    return set(
        await db.scalars(
            select(Message.conversation_id).where(among, matches).group_by(Message.conversation_id)
        )
    )


async def _with_word_forms(db: AsyncSession, words: list[str]) -> list[_Term]:
    """Which terms have word forms: words that are not left out as stop words."""
    shaped = [word for word in words if _WORD.fullmatch(word)]
    kept: set[str] = set()
    if shaped:
        row = (
            await db.execute(
                select(*[func.numnode(_query(w)).label(f"w{n}") for n, w in enumerate(shaped)])
            )
        ).one()
        kept = {word for word, nodes in zip(shaped, row, strict=True) if nodes}
    return [_Term(word, word in kept) for word in words]


async def _narrowed(db: AsyncSession, owner: str, terms: Sequence[_Term]) -> set[str] | None:
    """The conversations that can match, taken from the indexes through the first of `terms`
    that is rare; None when none is."""
    for term in [t for t in terms if _INDEXED.search(t.text)][:PROBES]:
        # Small tables and rough estimates would read the messages one by one.
        await db.execute(text("SET LOCAL enable_seqscan = off"))
        in_messages = list(
            await db.scalars(
                select(Message.conversation_id)
                .where(_message_matches(term, True, indexed=True))
                .limit(RARE_ROWS)
            )
        )
        await db.execute(text("SET LOCAL enable_seqscan = on"))
        if len(in_messages) >= RARE_ROWS:
            continue
        in_titles = list(
            await db.scalars(
                select(Conversation.id)
                .where(Conversation.owner == owner, _title_matches(term, True))
                .limit(RARE_ROWS)
            )
        )
        if len(in_titles) < RARE_ROWS:
            return {*in_messages, *in_titles}
    return None


def _query(term: str) -> ColumnElement[str]:
    value = bindparam(None, term, String)
    german = func.plainto_tsquery(literal_column("'german'::regconfig"), value)
    english = func.plainto_tsquery(literal_column("'english'::regconfig"), value)
    return german.op("||")(english)


def _contains(
    column: InstrumentedAttribute[str], term: str, postgresql: bool, *, indexed: bool = True
) -> ColumnElement[bool]:
    if not postgresql:
        return func.instr(func.work_casefold(column), term.casefold()) > 0
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    # An ASCII term folds its case the same way in the collation "C", which reads a text about
    # three times faster; the index serves the column's own collation only.
    if not indexed and term.isascii():
        return column.collate("C").ilike(f"%{escaped}%")
    return column.ilike(f"%{escaped}%")


def _message_matches(term: _Term, postgresql: bool, *, indexed: bool) -> ColumnElement[bool]:
    contains = _contains(Message.content, term.text, postgresql, indexed=indexed)
    if not term.words:
        return contains
    # The word index first: it is the cheaper test of the two.
    return or_(_VECTOR.op("@@")(_query(term.text)), contains)


def _title_matches(term: _Term, postgresql: bool) -> ColumnElement[bool]:
    contains = _contains(Conversation.title, term.text, postgresql)
    if not term.words:
        return contains
    german = func.to_tsvector(literal_column("'german'::regconfig"), Conversation.title)
    english = func.to_tsvector(literal_column("'english'::regconfig"), Conversation.title)
    return or_(contains, german.op("||")(english).op("@@")(_query(term.text)))


async def _places(
    db: AsyncSession, page: Sequence[Conversation], terms: Sequence[_Term], postgresql: bool
) -> list[Hit]:
    """Where each conversation of the page matches: the first message that holds the most
    terms."""
    if not page:
        return []
    matches = [_message_matches(term, postgresql, indexed=False) for term in terms]
    columns: list[Label[bool]] = [match.label(f"t{n}") for n, match in enumerate(matches)]
    rows = await db.execute(
        select(Message.conversation_id, Message.id, Message.role, Message.position, *columns).where(
            Message.conversation_id.in_([c.id for c in page]), or_(*matches)
        )
    )
    best: dict[str, tuple[tuple[int, int], str, Literal["user", "assistant"]]] = {}
    for row in rows:
        rank = (-sum(bool(value) for value in row[4:]), row.position)
        if row.conversation_id not in best or rank < best[row.conversation_id][0]:
            role: Literal["user", "assistant"] = "user" if row.role == "user" else "assistant"
            best[row.conversation_id] = (rank, row.id, role)
    contents: dict[str, str] = {}
    if best:
        chosen = [message_id for _, message_id, _ in best.values()]
        found = await db.execute(select(Message.id, Message.content).where(Message.id.in_(chosen)))
        contents = {row.id: row.content for row in found}
    hits = []
    for conversation in page:
        place = best.get(conversation.id)
        if place is None:
            hits.append(Hit(conversation, None, None, ()))
            continue
        _, message_id, role = place
        snippet = await _snippet(db, contents[message_id], terms, postgresql)
        hits.append(Hit(conversation, message_id, role, snippet))
    return hits


async def _snippet(
    db: AsyncSession, content: str, terms: Sequence[_Term], postgresql: bool
) -> tuple[Part, ...]:
    # The longest first, so that a term inside a longer one does not cut its mark in two.
    written = re.compile(
        "|".join(re.escape(t.text) for t in sorted(terms, key=lambda t: -len(t.text))),
        re.IGNORECASE,
    )
    first = written.search(content)
    if first is not None:
        return _around(content, first.start(), first.end(), written)
    if postgresql:
        marked = await _headline(db, content, terms)
        if marked:
            return marked
    return _around(content, 0, 0, written)


async def _headline(db: AsyncSession, content: str, terms: Sequence[_Term]) -> tuple[Part, ...]:
    """Where `content` holds another form of a word of the query, which PostgreSQL's headline
    knows; empty when it holds none."""
    forms = [_query(t.text) for t in terms if t.words]
    if not forms:
        return ()
    query = forms[0]
    for form in forms[1:]:
        query = query.op("||")(form)
    for start in range(0, min(len(content), SEARCH_TEXT_CHARS), HEADLINE_CHARS):
        piece = content[start : start + HEADLINE_CHARS]
        piece = piece.replace(_MARK_START, " ").replace(_MARK_STOP, " ")
        for language in ("'german'::regconfig", "'english'::regconfig"):
            headline = await db.scalar(
                select(
                    func.ts_headline(
                        literal_column(language),
                        bindparam(None, piece, String),
                        query,
                        _HEADLINE_OPTIONS,
                    )
                )
            )
            if headline and _MARK_START in headline:
                return _marked(headline)
    return ()


def _around(content: str, start: int, end: int, written: re.Pattern[str]) -> tuple[Part, ...]:
    """The text around the match from `start` to `end`, on one line, words left whole."""
    left = max(0, start - SNIPPET_BEFORE)
    right = min(len(content), end + SNIPPET_AFTER)
    if left > 0:
        gap = content.find(" ", left, start)
        left = gap + 1 if gap >= 0 else left
    if right < len(content):
        gap = content.rfind(" ", end, right)
        right = gap if gap >= 0 else right
    window = " ".join(content[left:right].split())
    if left > 0:
        window = "… " + window
    if right < len(content):
        window += " …"
    parts: list[Part] = []
    done = 0
    for found in written.finditer(window):
        if found.start() > done:
            parts.append(Part(window[done : found.start()]))
        parts.append(Part(found.group(), True))
        done = found.end()
    if done < len(window):
        parts.append(Part(window[done:]))
    return tuple(parts)


def _marked(headline: str) -> tuple[Part, ...]:
    """PostgreSQL's headline as parts."""
    # Split with the marked text in a group: every second piece is a match.
    pieces = re.split(f"{_MARK_START}(.*?){_MARK_STOP}", " ".join(headline.split()))
    return tuple(Part(piece, n % 2 == 1) for n, piece in enumerate(pieces) if piece)
