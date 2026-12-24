"""Three-way merge of prose documents: blocks first, then words inside a block that both sides changed."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from itertools import pairwise
from typing import Any

import regex

from foundation.domain.errors import InvalidInput

SIMILAR = 0.5  # word similarity needed to treat two blocks as versions of one block
MAX_BLOCKS = 3_000
MAX_PAIRS = 40_000  # blocks compared with each other in one rewritten part
MAX_TOKEN_PAIRS = 4_000_000  # about 2,000 words on each side of one block
MAX_WARNINGS = 5
WRAPPED = 120  # characters; text with longer lines has one paragraph per line, as Word saves it

type Diff = list[tuple[str, str]]


@dataclass(frozen=True)
class Block:
    kind: str  # heading, item, row, code, meta, para
    text: str
    joined: bool = field(default=False, compare=False)  # no blank line before it

    @property
    def layout(self) -> str:
        """The kind, and for lines and list items whether a blank line comes before them."""
        if self.kind == "para" and self.joined:
            return "line"
        return "spaced item" if self.kind == "item" and not self.joined else self.kind


@dataclass
class Segment:
    """One piece of the merged document.

    status: same, auto (only one side changed), combined (both changed different words), conflict.
    ``proposal`` is None for conflicts: a person has to choose. A and B are the names in all texts.
    """

    status: str
    kind: str
    base: str | None
    a: str | None
    b: str | None
    proposal: str | None
    reason: str = ""
    facts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    section: str = ""

    @property
    def needs_approval(self) -> bool:
        return self.status in {"conflict", "combined"} or bool(self.warnings)


def compare(texts: Mapping[str, str]) -> list[dict[str, Any]]:
    """The merged document with word differences, as JSON values, because it runs in a process of its own."""
    found = []
    for s in merge(texts["base"], texts["a"], texts["b"]):
        changed = s.status != "same"
        found.append(asdict(s) | {
            "needs_approval": s.needs_approval,
            "diff_a": word_diff(s.base, s.a) if changed else [],
            "diff_b": word_diff(s.base, s.b) if changed else [],
        })
    return found


def _lines(text: str) -> list[str]:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def one_line_each(text: str) -> bool:
    """Is every paragraph a line of its own, without blank lines between them?"""
    lines = _lines(text)
    return any(max(len(x), len(y)) > WRAPPED and x.strip() and y.strip() for x, y in pairwise(lines))


def _end(line: str) -> str:
    """Two spaces at the end are a line break in Markdown. Other spaces there mean nothing."""
    return line.rstrip() + ("  " if line.endswith("  ") else "")


def parse_blocks(text: str, by_line: bool = False) -> list[Block]:
    lines = _lines(text)
    out: list[Block] = []
    i = 0
    if lines and lines[0].strip() == "---":
        end = next((j for j in range(1, len(lines)) if lines[j].strip() == "---"), None)
        if end:
            out.append(Block("meta", "\n".join(lines[:end + 1])))
            i = end + 1
    item = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+\S")
    special = re.compile(r"^(?:#{1,6}\s|\s*(?:```|~~~)|\s*\|)")
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        start = i
        fence = re.match(r"^\s*(```+|~~~+)", line)
        if fence:
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence[1]):
                i += 1
            i += 1
            out.append(Block("code", "\n".join(lines[start:i])))
        elif re.match(r"^#{1,6}\s", line):
            i += 1
            out.append(Block("heading", line.rstrip()))
        elif line.lstrip().startswith("|"):
            i += 1
            out.append(Block("row", line.rstrip()))
        elif by_line and not item.match(line):
            i += 1
            out.append(Block("para", line.rstrip(), joined=start > 0 and bool(lines[start - 1].strip())))
        else:
            kind = "item" if item.match(line) else "para"
            i += 1
            while (
                i < len(lines) and lines[i].strip() and not by_line
                and not item.match(lines[i]) and not special.match(lines[i])
            ):
                i += 1
            joined = kind == "item" and start > 0 and bool(lines[start - 1].strip())
            out.append(Block(kind, "\n".join(map(_end, lines[start:i])).rstrip(), joined))
    return out


def join_blocks(parts: list[tuple[str, str]]) -> str:
    """The text of (layout, text) pairs."""
    out = ""
    previous = None
    for kind, text in parts:
        if not text.strip():
            continue
        tight = (
            kind == "line"
            or (kind == "row" and previous == "row")
            or (kind == "item" and previous in {"item", "spaced item"})
        )
        out += ("" if previous is None else "\n" if tight else "\n\n") + text
        previous = kind
    return out + "\n" if out else ""


def tokens(text: str) -> list[str]:
    return regex.findall(r"\s+|\w+(?:[.,:'’-]\w+)*|[^\w\s]", text)


def _too_long(x: Sequence[str], y: Sequence[str]) -> bool:
    """Comparing takes time in proportion to both lengths."""
    return len(x) * len(y) > MAX_TOKEN_PAIRS


def _similarity(x: str, y: str) -> float:
    a, b = re.findall(r"\w+", x.lower()), re.findall(r"\w+", y.lower())
    if not a and not b:
        return 1.0 if x == y else 0.0
    m = SequenceMatcher(None, a, b, autojunk=False)
    rough = m.quick_ratio()
    if rough < SIMILAR or _too_long(a, b):
        return rough
    return m.ratio()


def align(base: list[Block], other: list[Block]) -> dict[int, int]:
    """Map base block index to its counterpart in the other version, keeping order."""
    pairs: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, base, other, autojunk=False).get_opcodes():
        if tag == "equal":
            pairs.update(zip(range(i1, i2), range(j1, j2), strict=True))
        elif tag == "replace":
            pairs.update(_fuzzy(base, other, i1, i2, j1, j2))
    return pairs


def _fuzzy(base: list[Block], other: list[Block], i1: int, i2: int, j1: int, j2: int) -> dict[int, int]:
    n, m = i2 - i1, j2 - j1
    if n * m > MAX_PAIRS:
        return {}
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    sim = [[0.0] * m for _ in range(n)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            x, y = base[i1 + i], other[j1 + j]
            if x.kind == y.kind:
                s = _similarity(x.text, y.text)
                sim[i][j] = s if s >= SIMILAR else 0.0
            match = sim[i][j] + score[i + 1][j + 1] if sim[i][j] else 0.0
            score[i][j] = max(match, score[i + 1][j], score[i][j + 1])
    found: dict[int, int] = {}
    i = j = 0
    while i < n and j < m:
        if sim[i][j] and score[i][j] == sim[i][j] + score[i + 1][j + 1]:
            found[i1 + i] = j1 + j
            i, j = i + 1, j + 1
        elif score[i][j] == score[i + 1][j]:
            i += 1
        else:
            j += 1
    return found


def merge_words(base: str, a: str, b: str) -> str | None:
    """Combine edits to different words. Returns None when edits touch or overlap, or the text is very long."""
    bt, at, ct = tokens(base), tokens(a), tokens(b)
    if _too_long(bt, at) or _too_long(bt, ct):
        return None

    def edits(new: list[str]) -> list[tuple[int, int, tuple[str, ...]]]:
        opcodes = SequenceMatcher(None, bt, new, autojunk=False).get_opcodes()
        return [(i1, i2, tuple(new[j1:j2])) for tag, i1, i2, j1, j2 in opcodes if tag != "equal"]

    ea, eb = edits(at), edits(ct)
    for x in ea:
        for y in eb:
            # One untouched token (a space) between edits is still too close to combine safely.
            if x != y and x[0] <= y[1] + 1 and y[0] <= x[1] + 1:
                return None
    out: list[str] = []
    pos = 0
    for lo, hi, new in sorted(set(ea) | set(eb)):
        out += bt[pos:lo]
        out += new
        pos = hi
    return "".join(out + bt[pos:])


UNITS = (
    r"(?:%|percent|(?:business |calendar |working )?(?:days?|weeks?|months?|years?|hours?|minutes?)|"
    r"people|users|km|kg|GB|MB)"
)
MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
FACT = re.compile(
    rf"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|k|m))?\b|\d{{4}}-\d{{2}}-\d{{2}}|"
    rf"\b\d{{1,2}}\s+{MONTHS}(?:\s+\d{{4}})?|\b{MONTHS}\s+\d{{1,2}}(?:,?\s+\d{{4}})?|"
    rf"\b\d[\d,]*(?:\.\d+)?\s?{UNITS}(?!\w)|\b\d[\d,]*(?:\.\d+)?)",
    re.I,
)
FORCE = re.compile(
    r"\b(?:must not|shall not|may not|will not|should not|cannot|must|shall|(?-i:may)|should|will|not|never|no|only|"
    r"optional|required)\b",
    re.I,
)


def _canon(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower()).strip()


def facts(text: str | None, force: bool = True) -> list[str]:
    if not text:
        return []
    text = re.sub(r"^\s*\d{1,3}[.)]\s", "", text)  # list numbering is not a fact
    found = [_canon(m.group(0)) for m in FACT.finditer(text)]
    if force:
        found += [_canon(m.group(0)) for m in FORCE.finditer(text)]
    return list(dict.fromkeys(found))


def fact_notes(base: str | None, a: str | None, b: str | None) -> list[str]:
    """Describe changed numbers and dates, and separately changed words of obligation such as may or must."""
    def split(text: str | None) -> tuple[list[str], list[str]]:
        values = facts(text, False)
        return values, [f for f in facts(text) if f not in values]

    notes = []
    for name, text in (("A", a), ("B", b)):
        if text is None or text == base:
            continue
        for old, new in zip(split(base), split(text), strict=True):
            gone, added = [f for f in old if f not in new], [f for f in new if f not in old]
            if gone and added:
                notes.append(f"{name} changes {', '.join(gone)} to {', '.join(added)}")
            elif added:
                notes.append(f"{name} adds {', '.join(added)}")
            elif gone:
                notes.append(f"{name} removes {', '.join(gone)}")
    return notes


def _segment(kind: str, base: str | None, a: str | None, b: str | None) -> Segment:
    def seg(status: str, proposal: str | None, reason: str) -> Segment:
        return Segment(status, kind, base, a, b, proposal, reason, [] if status == "same" else fact_notes(base, a, b))

    if a == b:
        if a == base:
            return seg("same", base, "")
        return seg("auto", a, "Both versions removed this." if a is None else "Both versions made the same change.")
    if a == base:
        return seg("auto", b, "Only B removed this." if b is None else "Only B changed this.")
    if b == base:
        return seg("auto", a, "Only A removed this." if a is None else "Only A changed this.")
    if a is None or b is None:
        gone, kept = ("A", "B") if a is None else ("B", "A")
        return seg("conflict", None, f"{gone} removed this while {kept} edited it.")
    if base is None:
        return seg("conflict", None, "Both versions added different text in the same place.")
    if kind in {"code", "meta"}:
        return seg("conflict", None, "Both versions changed this. Code and settings are never combined automatically.")
    combined = merge_words(base, a, b)
    if combined is None:
        return seg("conflict", None, "Both versions changed the same words, or words next to each other.")
    return seg("combined", combined, "Each version changed different words. Read the result before you approve it.")


def merge(base_text: str, a_text: str, b_text: str) -> list[Segment]:
    texts = base_text, a_text, b_text
    by_line = any(map(one_line_each, texts))
    base, a, b = (parse_blocks(text, by_line) for text in texts)
    if max(len(base), len(a), len(b)) > MAX_BLOCKS:
        raise InvalidInput(f"The document has more than {MAX_BLOCKS:,} paragraphs and lines. Split it into parts.")
    pa, pb = align(base, a), align(base, b)
    used_a, used_b = set(pa.values()), set(pb.values())
    out: list[Segment] = []
    ia = ib = 0

    def inserts(side: list[Block], used: set[int], start: int, stop: int) -> list[Block]:
        return [side[k] for k in range(start, stop) if k not in used]

    def gap(end_a: int, end_b: int) -> None:
        nonlocal ia, ib
        new_a, new_b = inserts(a, used_a, ia, end_a), inserts(b, used_b, ib, end_b)
        ia, ib = max(ia, end_a), max(ib, end_b)
        for x in [x for x in new_a if x in new_b]:
            if x in new_a and x in new_b:
                out.append(_segment(x.layout, None, x.text, x.text))
                new_a.remove(x)
                new_b.remove(x)
        if new_a and new_b:
            kind = new_a[0].layout if len({x.kind for x in new_a + new_b}) == 1 else "para"
            both = [join_blocks([(x.layout, x.text) for x in new]).rstrip("\n") for new in (new_a, new_b)]
            out.append(_segment(kind, None, *both))
            return
        for x in new_a:
            notes = fact_notes(None, x.text, None)
            out.append(Segment("auto", x.layout, None, x.text, None, x.text, "Only A added this.", notes))
        for x in new_b:
            notes = fact_notes(None, None, x.text)
            out.append(Segment("auto", x.layout, None, None, x.text, x.text, "Only B added this.", notes))

    for i, block in enumerate(base):
        ja, jb = pa.get(i), pb.get(i)
        gap(ja if ja is not None else ia, jb if jb is not None else ib)
        new_a, new_b = a[ja].text if ja is not None else None, b[jb].text if jb is not None else None
        out.append(_segment(block.layout, block.text, new_a, new_b))
        ia, ib = (ja + 1 if ja is not None else ia), (jb + 1 if jb is not None else ib)
    gap(len(a), len(b))
    _sections(out)
    _stale(out)
    return out


def _sections(segments: list[Segment]) -> None:
    current = ""
    for s in segments:
        if s.kind == "heading":
            current = (s.proposal or s.a or s.b or s.base or "").lstrip("# ").strip()
        s.section = current


def _stale(segments: list[Segment]) -> None:
    """Warn when one side replaced a value but another place in the result still uses the old one."""
    saying: defaultdict[str, list[tuple[Segment, set[str]]]] = defaultdict(list)
    for s in segments:
        final = (s.proposal if s.proposal is not None else (s.a or s.b)) or ""
        words = set(re.findall(r"[a-z]{4,}", final.lower()))
        for fact in facts(final, False):
            saying[fact].append((s, words))
    for origin in segments:
        for name, text in (("A", origin.a), ("B", origin.b)):
            if origin.base is None or text is None or text == origin.base:
                continue
            old, new = facts(origin.base, False), facts(text, False)
            gone, added = [f for f in old if f not in new], [f for f in new if f not in old]
            # Bare numbers repeat by accident, so only values with a unit, currency or month count.
            if len(gone) != 1 or len(added) != 1 or not re.search(r"[^\d.,\s]", gone[0]):
                continue
            words = set(re.findall(r"[a-z]{4,}", origin.base.lower())) - set(re.findall(r"[a-z]+", gone[0]))
            where = f" in '{origin.section}'" if origin.section else ""
            for s, others in saying[gone[0]]:
                shared = sorted(words & others)
                if s is origin or len(shared) < 2 or len(s.warnings) >= MAX_WARNINGS:
                    continue
                note = (
                    f"Still says {gone[0]}, but {name} changed {gone[0]} to {added[0]}{where}. "
                    f"Shared words: {', '.join(shared[:4])}."
                )
                if note not in s.warnings:
                    s.warnings.append(note)


def word_diff(old: str | None, new: str | None) -> Diff:
    """Pairs of `same`, `add` or `del` with a text."""
    o, n = tokens(old or ""), tokens(new or "")
    if _too_long(o, n):
        return [("same", old or "")] if old == new else [("del", old or ""), ("add", new or "")]
    out: Diff = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, o, n, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(("same", "".join(o[i1:i2])))
        else:
            if i2 > i1:
                out.append(("del", "".join(o[i1:i2])))
            if j2 > j1:
                out.append(("add", "".join(n[j1:j2])))
    return out
