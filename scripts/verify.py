#!/usr/bin/env python3
"""Independent checks on output/ produced by scripts/clean_and_split.py.
Prints PASS/FAIL per check; exit code 1 if any check fails."""
import csv
import hashlib
import html
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIG = ROOT / "data" / "original"
OUT = ROOT / "output"
ID_RE = re.compile(r"^PG-\d{3}#[1-9]\d*$")
TAG_RE = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>")
ENT_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")
HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
LIST_RE = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+")
SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
BLOCK_TAGS = {"div", "br", "details", "summary", "p"}

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))


def tokens(text):
    out = []
    for line in text.split("\n"):
        if SEP_RE.match(line) or line.strip() == "---":
            continue
        m = HEAD_RE.match(line)
        if m:
            line = m.group(2)
        line = LIST_RE.sub("", line, count=1)
        line = line.replace("|", " ").replace("**", "").replace("__", "")
        out += [t.strip("*") for t in line.split() if t.strip("*")]
    return out


def strip_markup_raw(text):
    text = html.unescape(text).replace("\xa0", " ")
    return TAG_RE.sub(lambda m: " " if m.group(1).lower() in BLOCK_TAGS else "", text)


def read_csv(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# 1. hashes
want = {}
for line in (ROOT / "data" / "original.sha256").read_text(encoding="utf-8").splitlines():
    h, name = line.split(maxsplit=1)
    want[name.lstrip("*")] = h
bad = [n for n, h in want.items() if hashlib.sha256((ORIG / n).read_bytes()).hexdigest() != h]
check("original files' SHA-256 match data/original.sha256", len(want) == 2 and not bad, f"mismatch: {bad}")

pages = read_csv(OUT / "pages_clean.csv")
secs = read_csv(OUT / "sections.csv")
jsonl = [json.loads(l) for l in (OUT / "sections.jsonl").read_text(encoding="utf-8").splitlines()]
check("sections.jsonl matches sections.csv",
      len(jsonl) == len(secs) and all(str(j[k]) == s[k] for j, s in zip(jsonl, secs) for k in s),
      f"{len(jsonl)} vs {len(secs)}")
check("pages_clean.csv has 120 rows", len(pages) == 120, str(len(pages)))

# 2. no HTML / entities
dirty = [p["page_id"] for p in pages if TAG_RE.search(p["clean_body_markdown"]) or ENT_RE.search(p["clean_body_markdown"]) or "\xa0" in p["clean_body_markdown"]]
dirty += [s["section_id"] for s in secs if TAG_RE.search(s["section_text"]) or ENT_RE.search(s["section_text"]) or "\xa0" in s["section_text"]]
check("no HTML tags or &nbsp;/entities in any body or section", not dirty, str(dirty[:10]))

# 3. consecutive duplicate headings
dups = []
for p in pages:
    heads = [HEAD_RE.match(l).group(2) for l in p["clean_body_markdown"].split("\n") if HEAD_RE.match(l)]
    dups += [p["page_id"] for a, b in zip(heads, heads[1:]) if a.strip().lower() == b.strip().lower()]
for s in secs:
    ls = s["section_text"].split("\n")
    dups += [s["section_id"] for a, b in zip(ls, ls[1:]) if a.strip() and a.strip() == b.strip()]
check("no consecutive duplicate headings (or duplicate lines in sections)", not dups, str(dups))

# 4. size bounds
oob = [s["section_id"] for s in secs
       if not (20 <= int(s["body_word_count"]) <= 100) and "under_min" not in s["flags"].split(";")]
check("every section 20-100 body words unless flagged under_min", not oob, str(oob))
wrong_count = [s["section_id"] for s in secs
               if len(tokens(s["section_text"].split("\n", 1)[1] if "\n" in s["section_text"] else "")) != int(s["body_word_count"])]
check("body_word_count matches recount of section body", not wrong_count, str(wrong_count[:10]))
wrong_flag = [s["section_id"] for s in secs if "under_min" in s["flags"] and int(s["body_word_count"]) >= 20]
check("under_min flag only on sections under 20 words", not wrong_flag, str(wrong_flag))

# 5-7. ids
ids = [s["section_id"] for s in secs]
check("every section_id matches ^PG-\\d{3}#[1-9]\\d*$ and is unique",
      all(ID_RE.match(i) for i in ids) and len(set(ids)) == len(ids),
      str([i for i in ids if not ID_RE.match(i)] + [i for i, c in Counter(ids).items() if c > 1]))
check("part before '#' equals page_id on the same row",
      all(s["section_id"].split("#")[0] == s["page_id"] for s in secs))
seq, order, ok_seq = defaultdict(list), [], True
for s in secs:
    if s["page_id"] not in seq:
        order.append(s["page_id"])
    elif order[-1] != s["page_id"]:
        ok_seq = False  # page's sections not contiguous
    seq[s["page_id"]].append(int(s["section_id"].split("#")[1]))
bad_seq = [p for p, ns in seq.items() if ns != list(range(1, len(ns) + 1))]
check("within each page numbers are exactly 1..n in file order", ok_seq and not bad_seq, str(bad_seq))
check("every page in pages_clean.csv has a #1 section",
      all(f"{p['page_id']}#1" in set(ids) for p in pages))

# 8. no words lost: original - logged removed + logged added == clean (multisets)
lost = []
for p in pages:
    orig = Counter(tokens(strip_markup_raw(p["page_body_markdown"])))
    body = p["clean_body_markdown"].split("\n")
    assert body[0] == f"# {p['page_title']}"
    clean = Counter(tokens("\n".join(body[1:])))
    exp = orig.copy()
    for a in json.loads(p["cleaning_actions"]):
        exp.subtract(Counter(tokens(a.get("removed", ""))))
        exp.update(Counter(tokens(a.get("added", ""))))
    exp = +exp
    if exp != clean:
        lost.append((p["page_id"], dict(exp - clean), dict(clean - exp)))
check("no words lost: original minus logged removals plus logged labels == cleaned text",
      not lost, "; ".join(f"{pid} missing={m} extra={e}" for pid, m, e in lost[:5]))

# 9. sections cover the cleaned body exactly
gap = []
by_page = defaultdict(list)
for s in secs:
    by_page[s["page_id"]].append(s)
for p in pages:
    body = p["clean_body_markdown"].split("\n")[1:]
    want_t = Counter(tokens("\n".join(body)))
    got = Counter()
    prev_head = None
    for s in by_page[p["page_id"]]:
        first, _, rest = s["section_text"].partition("\n")
        got.update(tokens(rest))
        head = s["heading"]
        cont = "split" in s["flags"] and head == prev_head
        if head != p["page_title"] and not cont:
            got.update(tokens(head))
        prev_head = head
    if got != want_t:
        gap.append((p["page_id"], dict(want_t - got), dict(got - want_t)))
check("sections together contain exactly the cleaned body words", not gap,
      "; ".join(f"{pid} missing={m} extra={e}" for pid, m, e in gap[:5]))

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
