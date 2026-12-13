#!/usr/bin/env python3
"""Deterministic cleaner/splitter for the messy Notion export.

Reads data/original/ (never writes there), writes output/:
  pages_clean.csv, sections.csv, sections.jsonl, cleaning_report.md

Every edit that changes the word sequence is logged per page in
cleaning_actions (JSON list). Entries carry "removed" / "added" text so
scripts/verify.py can prove: original_tokens - removed + added == clean_tokens.
"""
import csv
import html
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIG = ROOT / "data" / "original"
OUT = ROOT / "output"
MIN_WORDS, MAX_WORDS = 20, 100

ORIG_COLS = ["page_id", "page_title", "workspace", "parent_page_id", "page_url",
             "page_body_markdown", "last_edited_at", "page_type", "word_count",
             "export_warning"]
SECTION_COLS = ["section_id", "page_id", "page_title", "workspace", "page_url",
                "last_edited_at", "heading", "merged_headings", "section_text",
                "body_word_count", "flags"]

# ---------------------------------------------------------------- tokenising
HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
LIST_RE = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+")
SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
TAG_RE = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>")
BLOCK_TAGS = {"div", "br", "details", "summary", "p"}
ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")


def md_tokens(text):
    """Whitespace tokens after removing markdown syntax (#, |, ---, list
    markers, bold/italic marks)."""
    toks = []
    for line in text.split("\n"):
        if SEP_RE.match(line) or line.strip() == "---":
            continue
        m = HEAD_RE.match(line)
        if m:
            line = m.group(2)
        line = LIST_RE.sub("", line, count=1)
        line = line.replace("|", " ").replace("**", "").replace("__", "")
        for t in line.split():
            t = t.strip("*")
            if t:
                toks.append(t)
    return toks


def wc(text):
    return len(md_tokens(text))


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- tables
def cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def row_md(cs):
    return "| " + " | ".join(cs) + " |"


def process_table(lines, page_id, actions, table_no):
    """Return list of units for a run of '|' lines."""
    header = cells(lines[0])
    rest = lines[1:]
    sep = None
    if rest and SEP_RE.match(rest[0]):
        sep = rest[0]
        rest = rest[1:]
    rows = [cells(r) for r in rest]
    n = len(header)
    sep_n = len(cells(sep)) if sep else 0
    consistent = all(len(r) == n for r in rows)
    if consistent:
        new_sep = "|" + "---|" * n
        units = []
        hdr_lines = [row_md(header), new_sep]
        if sep_n != n:
            actions.append({"action": "table_separator_fixed",
                            "detail": f"table {table_no}: header {n} cols, separator {sep_n} -> {n}; {len(rows)} rows all {n} cols"})
        if not rows:
            return [{"kind": "table", "lines": hdr_lines, "hdr": hdr_lines}]
        units.append({"kind": "table", "lines": hdr_lines + [row_md(rows[0])], "hdr": hdr_lines})
        for r in rows[1:]:
            units.append({"kind": "table_row", "lines": [row_md(r)], "hdr": hdr_lines})
        return units
    # convert to "Header: value" lines
    added, units, empty = [], [], 0
    for r in rows:
        out = []
        for i, c in enumerate(r):
            label = header[i] if i < len(header) and header[i] else "(unlabelled)"
            if c == "":
                empty += 1
            out.append(f"{label}: {c}".rstrip())
            added.append(f"{label}:")
        units.append({"kind": "row_block", "lines": out})
    shapes = ",".join(str(len(r)) for r in rows)
    actions.append({"action": "table_converted",
                    "detail": f"table {table_no}: header {n} cols, separator {sep_n}, row cell counts [{shapes}] -> Header: value lines"
                              + (f"; {empty} empty cell(s) kept as label-only lines" if empty else ""),
                    "removed": " ".join(header), "added": " ".join(added)})
    return units


# ---------------------------------------------------------------- cleaning
def is_struct(line):
    s = line.strip()
    return bool(HEAD_RE.match(s) or LIST_RE.match(s) or s.startswith("|"))


def clean_page(row):
    pid, title = row["page_id"], row["page_title"]
    body = row["page_body_markdown"]
    actions = []
    flags = []

    # 1. entities
    ents = Counter(ENTITY_RE.findall(body))
    if ents:
        body = html.unescape(body).replace("\xa0", " ")
        actions.append({"action": "entities_decoded",
                        "detail": ", ".join(f"{k} x{v}" for k, v in sorted(ents.items()))})

    # 2. HTML tags (keep all text)
    tags = Counter(m.group(1).lower() for m in TAG_RE.finditer(body))
    if tags:
        body = re.sub(r"</summary\s*>", "\n", body, flags=re.I)

        def repl(m):
            return " " if m.group(1).lower() in BLOCK_TAGS else ""
        body = TAG_RE.sub(repl, body)
        actions.append({"action": "html_stripped",
                        "detail": ", ".join(f"<{k}> x{v}" for k, v in sorted(tags.items()))})

    raw_lines = [re.sub(r"[ \t]+", " ", l).strip() for l in body.split("\n")]

    # 3. rejoin sentences split across (blank) lines
    lines = []
    blank_count = 0
    pending_blank = False
    for l in raw_lines:
        if l == "":
            blank_count += 1
            pending_blank = True
            continue
        if (lines and not is_struct(l) and not is_struct(lines[-1])
                and not re.search(r"[.!?:;]$", lines[-1]) and re.match(r"[a-z]", l)):
            actions.append({"action": "sentence_rejoined",
                            "detail": f"'{lines[-1][-40:]}' + '{l[:40]}'"
                                      + (" (across blank line)" if pending_blank else "")})
            lines[-1] = lines[-1] + " " + l
        else:
            lines.append(l)
        pending_blank = False
    if blank_count:
        actions.append({"action": "blank_lines_removed", "detail": f"{blank_count} empty line(s) (stray blanks or tag-only lines)"})

    # 4. headings -> sections
    sections = []  # dict(heading, synthetic, lines)
    cur = {"heading": title, "synthetic": True, "lines": []}
    for l in lines:
        m = HEAD_RE.match(l)
        if m:
            level, text = len(m.group(1)), norm(m.group(2))
            if level == 1 and norm(text).lower() == norm(title).lower():
                actions.append({"action": "body_h1_dropped", "detail": f"'{text}' repeats page_title",
                                "removed": text})
                continue
            if level != 2:
                actions.append({"action": "heading_relevelled", "detail": f"H{level} '{text}' -> H2"})
            if cur["lines"] or not cur["synthetic"]:
                sections.append(cur)
            cur = {"heading": text, "synthetic": False, "lines": []}
        else:
            cur["lines"].append(l)
    if cur["lines"] or not cur["synthetic"]:
        sections.append(cur)
    if not sections:
        sections = [{"heading": title, "synthetic": True, "lines": []}]

    # 5. collapse consecutive identical headings (merge their bodies)
    merged = []
    for s in sections:
        if merged and not s["synthetic"] and not merged[-1]["synthetic"] \
                and norm(s["heading"]) == norm(merged[-1]["heading"]):
            actions.append({"action": "duplicate_heading_collapsed", "detail": f"'{s['heading']}'",
                            "removed": s["heading"]})
            merged[-1]["lines"].extend(s["lines"])
        else:
            merged.append(s)
    sections = merged

    # 6. collapse consecutive identical lines, then identical sentences in a line
    for s in sections:
        out = []
        for l in s["lines"]:
            if out and norm(out[-1]) == norm(l):
                actions.append({"action": "duplicate_line_collapsed", "detail": f"'{l[:60]}'", "removed": l})
                continue
            out.append(l)
        s["lines"] = out
        for i, l in enumerate(s["lines"]):
            if is_struct(l):
                continue
            sents = re.split(r"(?<=[.!?])\s+", l)
            keep = []
            for st in sents:
                if keep and norm(keep[-1]) == norm(st):
                    actions.append({"action": "duplicate_sentence_collapsed", "detail": f"'{st[:60]}'", "removed": st})
                    continue
                keep.append(st)
            s["lines"][i] = " ".join(keep)

    # 7. units (tables, list items, paragraphs)
    table_no = 0
    for s in sections:
        units, ls, i = [], s["lines"], 0
        while i < len(ls):
            if ls[i].startswith("|"):
                j = i
                while j < len(ls) and ls[j].startswith("|"):
                    j += 1
                table_no += 1
                units.extend(process_table(ls[i:j], pid, actions, table_no))
                i = j
                continue
            units.append({"kind": "item" if LIST_RE.match(ls[i]) else "para", "lines": [ls[i]]})
            i += 1
        s["units"] = units

    if row["export_warning"] == "truncated_body":
        flags.append("truncated")
    if any(a["action"] == "table_converted" for a in actions):
        flags.append("table_converted")
    return sections, actions, flags


def render_units(units, owner=None):
    """Render units in document order. Heading markers render as plain lines,
    except the marker of the section's own (displayed) heading."""
    out = []
    prev = None
    for u in units:
        if u["kind"] == "heading":
            if u["id"] == owner:
                continue
            out.append(u["lines"][0])
            prev = "heading"
            continue
        if u["kind"] == "row_block" and prev == "row_block":
            out.append("")
        out.extend(u["lines"])
        prev = u["kind"]
    return "\n".join(out)


def units_wc(units, owner=None):
    return wc(render_units(units, owner))


# ---------------------------------------------------------------- splitting
def split_section(s):
    """Split a section over MAX_WORDS at unit (paragraph/item/row) breaks,
    falling back to sentence breaks inside an over-long paragraph."""
    units = []
    for u in s["units"]:
        if u["kind"] in ("para", "item") and units_wc([u]) > MAX_WORDS:
            sents = re.split(r"(?<=[.!?])\s+", u["lines"][0])
            buf = []
            for st in sents:
                if buf and wc(" ".join(buf + [st])) > MAX_WORDS:
                    units.append({"kind": u["kind"], "lines": [" ".join(buf)]})
                    buf = []
                buf.append(st)
            if buf:
                units.append({"kind": u["kind"], "lines": [" ".join(buf)]})
        else:
            units.append(u)
    parts, cur = [], []
    for u in units:
        cand = cur + [u]
        if cur and units_wc(cand) > MAX_WORDS:
            parts.append(cur)
            first = u
            if first["kind"] == "table_row":  # repeat table header
                first = {"kind": "table", "lines": first["hdr"] + first["lines"], "hdr": first["hdr"]}
            cur = [first]
        else:
            cur = cand
    if cur:
        parts.append(cur)
    return parts


# ---------------------------------------------------------------- main
def main():
    matches = sorted(ORIG.glob("Notion Workspace Pages Export*.csv"))
    if len(matches) != 1:
        raise SystemExit(f"expected exactly one export CSV in {ORIG}, found {matches}")
    src = matches[0]
    with open(src, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [c for c in rows[0].keys()] == ORIG_COLS, rows[0].keys()

    OUT.mkdir(exist_ok=True)
    page_out, sec_out = [], []
    defect_counts = Counter()
    pages_with = defaultdict(set)
    under_min = []
    table_log = []
    notes = []

    for row in rows:
        pid, title = row["page_id"], row["page_title"]
        sections, actions, pflags = clean_page(row)
        for a in actions:
            n = 1
            m = re.findall(r"x(\d+)", a["detail"]) if a["action"] in ("entities_decoded", "html_stripped") else None
            if m:
                n = sum(int(x) for x in m)
            defect_counts[a["action"]] += n
            pages_with[a["action"]].add(pid)
            if a["action"].startswith("table_"):
                table_log.append((pid, a["action"], a["detail"]))
        for s in sections:
            if not s["synthetic"] and norm(s["heading"]).lower() == norm(title).lower():
                notes.append(f"{pid}: a real H2 equals the page title ('{title}')")

        # clean body
        body_parts = [f"# {title}"]
        for s in sections:
            if not s["synthetic"]:
                body_parts.append(f"## {s['heading']}")
            if s["units"]:
                body_parts.append(render_units(s["units"]))
        clean_body = "\n".join(body_parts)
        clean_wc = sum(units_wc(s["units"]) for s in sections)

        # split (> MAX), then merge (< MIN). Each real heading is a marker unit
        # at its document position, so merged bodies keep source order.
        secs = []
        for k, s in enumerate(sections):
            mid = None if s["synthetic"] else f"h{k}"
            marker = [] if s["synthetic"] else [{"kind": "heading", "id": mid, "lines": [s["heading"]]}]
            base = {"heading": s["heading"], "owner": mid}
            if units_wc(s["units"]) > MAX_WORDS:
                for n, p in enumerate(split_section(s)):
                    secs.append(dict(base, units=(marker if n == 0 else []) + p, flags={"split"}))
            else:
                secs.append(dict(base, units=marker + s["units"], flags=set()))
        for s in secs:
            s["wc"] = units_wc(s["units"], s["owner"])

        stuck = set()
        while len(secs) > 1:
            cand = [i for i, s in enumerate(secs) if s["wc"] < MIN_WORDS and id(s) not in stuck]
            if not cand:
                break
            i = cand[0]
            s = secs[i]
            done = False
            for j in ([i - 1, i + 1] if i > 0 else [i + 1]):
                if not (0 <= j < len(secs)):
                    continue
                t = secs[j]
                new_units = t["units"] + s["units"] if j < i else s["units"] + t["units"]
                if units_wc(new_units, t["owner"]) <= MAX_WORDS:
                    t["units"] = new_units
                    t["wc"] = units_wc(new_units, t["owner"])
                    t["flags"] |= s["flags"] | {"merged"}
                    del secs[i]
                    done = True
                    break
            if not done:
                stuck.add(id(s))
        for s in secs:
            s["merged_headings"] = [u["lines"][0] for u in s["units"]
                                    if u["kind"] == "heading" and u["id"] != s["owner"]]

        for s in secs:
            if s["wc"] < MIN_WORDS:
                s["flags"].add("under_min")
                reason = ("whole page under 20 words" if len(secs) == 1
                          else "merging into either neighbour would exceed 100 words")
                s["reason"] = reason
        if "truncated" in pflags:
            secs[-1]["flags"].add("truncated")
        if any("under_min" in s["flags"] for s in secs):
            pflags.append("under_min")

        for n, s in enumerate(secs, 1):
            sid = f"{pid}#{n}"
            body = render_units(s["units"], s["owner"])
            heading = s["heading"]
            text = f"{title}\n{body}" if heading == title else f"{title} > {heading}\n{body}"
            fl = [f for f in ("under_min", "truncated", "split", "merged") if f in s["flags"]]
            sec_out.append({
                "section_id": sid, "page_id": pid, "page_title": title,
                "workspace": row["workspace"], "page_url": row["page_url"],
                "last_edited_at": row["last_edited_at"], "heading": heading,
                "merged_headings": " | ".join(s["merged_headings"]),
                "section_text": text, "body_word_count": s["wc"], "flags": ";".join(fl),
            })
            if "under_min" in s["flags"]:
                under_min.append((sid, s["wc"], s["reason"], title))

        page_out.append(dict(row, clean_body_markdown=clean_body, clean_word_count=clean_wc,
                             cleaning_actions=json.dumps(actions, ensure_ascii=False),
                             flags=";".join(pflags)))

    # ---- write CSV / JSONL
    with open(OUT / "pages_clean.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=ORIG_COLS + ["clean_body_markdown", "clean_word_count",
                                                      "cleaning_actions", "flags"])
        w.writeheader()
        w.writerows(page_out)
    with open(OUT / "sections.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SECTION_COLS)
        w.writeheader()
        w.writerows(sec_out)
    with open(OUT / "sections.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for s in sec_out:
            f.write(json.dumps({k: s[k] for k in SECTION_COLS}, ensure_ascii=False) + "\n")

    write_report(src, rows, page_out, sec_out, defect_counts, pages_with, table_log, under_min, notes)
    print(f"pages: {len(page_out)}  sections: {len(sec_out)}  under_min: {len(under_min)}")


# ---------------------------------------------------------------- report
STOP = {"a", "an", "the", "to", "for", "of", "and", "on", "in", "with", "from", "your", "my",
        "is", "was", "what", "who", "how", "why", "can", "i", "this", "at", "as", "-", "by"}
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def title_key(t):
    toks = set()
    for w in re.findall(r"[a-z0-9][a-z0-9\-]*", t.lower()):
        if w in STOP or DATE_RE.fullmatch(w):
            continue
        for suf in ("ing", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        toks.add(w)
    return toks


def stats(xs):
    return f"min {min(xs)}, median {statistics.median(xs):g}, max {max(xs)}"


def write_report(src, rows, pages, secs, counts, pages_with, table_log, under_min, notes):
    sec_by_page = defaultdict(list)
    for s in secs:
        sec_by_page[s["page_id"]].append(s["section_id"])
    pmap = {p["page_id"]: p for p in pages}

    def plist(ids):
        return "\n".join(f"  - {i} (last_edited_at {pmap[i]['last_edited_at']}; sections: {', '.join(sec_by_page[i])})"
                         for i in sorted(ids))

    L = ["# Cleaning report", "",
         f"Source: `data/original/{src.name}` ({len(rows)} pages). Generated by `scripts/clean_and_split.py` (deterministic, no LLM edits).", "",
         "## 1. Defects fixed", "",
         "| Fix | Count | Pages |", "|---|---|---|"]
    labels = {
        "html_stripped": "HTML tags stripped (text kept)",
        "entities_decoded": "HTML entities decoded (&nbsp; etc.)",
        "duplicate_heading_collapsed": "Consecutive duplicate headings collapsed",
        "duplicate_line_collapsed": "Consecutive duplicate lines collapsed",
        "duplicate_sentence_collapsed": "Consecutive duplicate sentences collapsed",
        "sentence_rejoined": "Split sentences rejoined",
        "blank_lines_removed": "Pages with empty lines removed",
        "body_h1_dropped": "Body H1 repeating page_title dropped",
        "heading_relevelled": "Headings re-levelled to H2",
        "table_separator_fixed": "Tables fixed by correcting separator row",
        "table_converted": "Tables converted to Header: value lines",
    }
    for k, lab in labels.items():
        ids = sorted(pages_with.get(k, []))
        L.append(f"| {lab} | {counts.get(k, 0)} | {', '.join(ids) if ids else '-'} |")
    trunc = [p["page_id"] for p in pages if "truncated" in p["flags"]]
    L += ["", f"Truncated bodies flagged (text left exactly as exported): {len(trunc)}: {', '.join(trunc)}", ""]

    L += ["### Every table touched", ""]
    for pid, act, det in table_log:
        L.append(f"- {pid}: {act} - {det}")

    # export_warning vs detected
    L += ["", "### export_warning label vs what was detected", ""]
    detect = {
        "embedded_html": {"html_stripped"},
        "broken_table": {"table_separator_fixed", "table_converted"},
        "duplicate_heading": {"duplicate_heading_collapsed"},
    }
    mism = []
    for p in pages:
        acts = {a["action"] for a in json.loads(p["cleaning_actions"])}
        ew = p["export_warning"]
        for lab, keys in detect.items():
            if ew == lab and not (acts & keys):
                mism.append(f"- {p['page_id']}: labelled {lab} but no such defect detected")
            if ew != lab and (acts & keys):
                mism.append(f"- {p['page_id']}: labelled `{ew}` but also had {', '.join(sorted(acts & keys))}")
        if ew != "duplicate_heading" and "duplicate_line_collapsed" in acts:
            mism.append(f"- {p['page_id']}: labelled `{ew}` but had duplicate lines")
        if ew not in ("embedded_html",) and "entities_decoded" in acts:
            mism.append(f"- {p['page_id']}: labelled `{ew}` but had HTML entities")
    L += mism or ["- none"]

    L += ["", "### Not safely fixable / judgment calls (flagged, not guessed)", "",
          f"- **Truncated bodies ({len(trunc)})**: left unfinished as exported; flagged `truncated` on the page and on its last section.",
          f"- **Tables that could not be repaired by fixing the separator ({counts.get('table_converted', 0)})**: rows have different cell counts from the header, so cells cannot be matched to columns with certainty. Converted positionally to `Header: value` lines; cells beyond the header are `(unlabelled): value`; empty cells kept as label-only lines (e.g. `(unlabelled):`) so no cell is dropped. Positional matching may be wrong for rows with a missing middle cell (e.g. PG-046 `Low | Log in tracker` has no Notify value; PG-090 `Security | IT admin` has no Last review).",
          "- **`<details><summary>X</summary>`**: summary text (`Exceptions`, `Steps`) kept as a plain line, not promoted to a heading, because it is not marked as a heading in the source. In PG-084 this means `Exceptions` + its text sit in a section headed by the page title.",
          "- **Text before the first heading** (e.g. PG-062 `Admins only`, PG-084, PG-045, PG-048, PG-098) becomes a section whose heading is the page title.",
          "- **Folded-in pre-heading sections** (heading = page title) do not add the page title as a body line (that would add words not in the body) and are not listed in merged_headings; the section still carries the `merged` flag.",
          "- **First-on-page merges into the next section**: the section is shown under the next section's heading (as specified), so its own heading line and text appear in the body *before* that heading's text. Body lines always stay in source order.",
          "- **Converted table labels add words**: `Header:` labels repeat on each row, so word counts for those pages include the repeated labels.",
          ]
    for n in notes:
        L.append(f"- {n}")

    # duplicates
    L += ["", "## 2. Identical titles and near-duplicate topics (no decisions made)", ""]
    by_title = defaultdict(list)
    for p in pages:
        by_title[norm(p["page_title"]).lower()].append(p["page_id"])
    groups = [ids for ids in by_title.values() if len(ids) > 1]
    L += [f"### Identical page_title ({len(groups)} groups)", ""]
    for ids in sorted(groups):
        L.append(f"- **{pmap[ids[0]]['page_title']}**")
        L.append(plist(ids))
    # near-duplicates: title-token Jaccard >= 0.5, dates ignored, identical titles excluded
    keys = {p["page_id"]: title_key(p["page_title"]) for p in pages}
    ids = [p["page_id"] for p in pages]
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    pairs = []
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            x, y = ids[a], ids[b]
            if norm(pmap[x]["page_title"]).lower() == norm(pmap[y]["page_title"]).lower():
                parent[find(x)] = find(y)
                continue
            ka, kb = keys[x], keys[y]
            if ka and kb and len(ka & kb) / len(ka | kb) >= 0.5:
                pairs.append((x, y))
                parent[find(x)] = find(y)
    comp = defaultdict(set)
    for x, y in pairs:
        comp[find(x)] |= {x, y}
    L += ["", f"### Near-duplicate topics ({len(comp)} clusters)", "",
          "Method: title tokens lower-cased, stop-words and dates removed, crude suffix stripping (-ing/-es/-s); "
          "pairs with Jaccard >= 0.5 are linked, clusters are connected components (identical-title pages join their cluster). "
          "This is a lexical signal only; pages in a cluster may cover different facts.", ""]
    for root, members in sorted(comp.items(), key=lambda kv: sorted(kv[1])[0]):
        allm = {i for i in ids if find(i) == root}
        L.append("- " + "; ".join(f"{i} '{pmap[i]['page_title']}'" for i in sorted(allm)))
        L.append(plist(allm))

    # counts
    cw = [int(p["clean_word_count"]) for p in pages]
    sw = [int(s["body_word_count"]) for s in secs]
    below = [s for s in secs if int(s["body_word_count"]) < MIN_WORDS]
    above = [s for s in secs if int(s["body_word_count"]) > MAX_WORDS]
    ratios = [int(p["word_count"]) / int(p["clean_word_count"]) for p in pages if int(p["clean_word_count"]) > 0]
    fl = Counter(f for s in secs for f in s["flags"].split(";") if f)
    L += ["", "## 3. Word counts", "",
          f"- clean_word_count per page ({len(pages)} pages): {stats(cw)}; total {sum(cw)}",
          f"- body_word_count per section ({len(secs)} sections): {stats(sw)}",
          f"- sections below 20: {len(below)} (all flagged under_min: {all('under_min' in s['flags'] for s in below)})",
          f"- sections above 100: {len(above)}",
          f"- section flags: " + ", ".join(f"{k} {v}" for k, v in sorted(fl.items())),
          f"- pages under 20 clean words: {sum(1 for c in cw if c < MIN_WORDS)}; pages over 100: {sum(1 for c in cw if c > MAX_WORDS)}",
          f"- median ratio stated word_count / clean_word_count: {statistics.median(ratios):.2f} "
          f"(min {min(ratios):.2f}, max {max(ratios):.2f}) - the stated column is not usable",
          "", "Why sections fall outside 20-100: every under-20 section is a page whose whole body is under 20 words "
          "(nothing to merge with) or whose neighbours could not absorb it within 100 words; see list below. "
          "No section exceeds 100 because no page body exceeds 100 words.", ""]

    L += ["## 4. Full under_min list", "", "| section_id | words | reason | page_title |", "|---|---|---|---|"]
    for sid, n, reason, t in under_min:
        L.append(f"| {sid} | {n} | {reason} | {t} |")
    (OUT / "cleaning_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
