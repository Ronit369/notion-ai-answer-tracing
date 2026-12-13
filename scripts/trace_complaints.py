#!/usr/bin/env python3
"""Trace the 25 complaints against the cleaned sections.

Inputs : output/sections.csv (cleaned, not the raw export)
         data/original/AI Answer Complaint Questions (25 complaints).csv (read only)
         scripts/trace_judgments.json (analyst verdicts + verbatim evidence)
Outputs: output/complaint_trace.csv, output/complaint_trace.md

Deterministic. Checks (PASS/FAIL, exit 1 on any FAIL):
  - every complaint has a judgment, with known verdict/root-cause values
  - every evidence section_id exists and its quote is verbatim in section_text
  - every absent_term matches zero sections (proves "not on any page")
  - every grounded_answer ends with "Source: <ids>" or "Source: none", and the
    cited ids are among that complaint's evidence ids
Also reports where a plain BM25 keyword search ranks the expected page for the
question, as a retrieval signal.
"""
import csv
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
COMPLAINTS = ROOT / "data" / "original" / "AI Answer Complaint Questions (25 complaints).csv"

AI_V = {"supported", "partly_supported", "contradicted", "unsupported"}
CUST_V = {"supported", "partly_supported", "unsupported", "not_disputed"}
ROOT_V = {"contradicts_docs", "no_source_in_docs", "invented_citation", "conflicting_pages"}
SOURCE_RE = re.compile(r"\nSource: (none|PG-\d{3}#[1-9]\d*(?:; PG-\d{3}#[1-9]\d*)*)$")
STOP = set("a an the to for of and on in with from is are be can do does we our i my it if what who how "
           "when where which any all only by at or as not no yes".split())

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))


def read_csv(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def tok(t):
    return [w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP]


def main():
    secs = read_csv(OUT / "sections.csv")
    by_id = {s["section_id"]: s for s in secs}
    cmps = read_csv(COMPLAINTS)
    J = json.loads((ROOT / "scripts" / "trace_judgments.json").read_text(encoding="utf-8"))

    # BM25 over section_text
    docs = [tok(s["section_text"]) for s in secs]
    n, avg = len(docs), sum(map(len, docs)) / len(docs)
    df = Counter(w for d in docs for w in set(d))
    tfs = [Counter(d) for d in docs]

    def rank_pages(q):
        qs = tok(q)
        sc = []
        for i, tf in enumerate(tfs):
            s = sum(math.log(1 + (n - df[w] + .5) / (df[w] + .5)) * tf[w] * 2.2 /
                    (tf[w] + 1.2 * (.25 + .75 * len(docs[i]) / avg)) for w in qs if w in tf)
            sc.append((-s, secs[i]["section_id"]))
        sc.sort()
        return [sid for _, sid in sc]

    missing = [c["complaint_id"] for c in cmps if c["complaint_id"] not in J]
    check("every complaint has a judgment", not missing and len(cmps) == 25, str(missing))

    bad_vocab, bad_quote, bad_absent, bad_source = [], [], [], []
    rows = []
    for c in cmps:
        cid = c["complaint_id"]
        j = J.get(cid)
        if not j:
            continue
        if j["ai_verdict"] not in AI_V or j["customer_verdict"] not in CUST_V or j["root_cause"] not in ROOT_V:
            bad_vocab.append(cid)
        ev_ids = []
        for e in j["evidence"]:
            s = by_id.get(e["section_id"])
            if not s or e["quote"] not in s["section_text"]:
                bad_quote.append(f"{cid}:{e['section_id']}")
            ev_ids.append(e["section_id"])
        absent_hits = {}
        for t in j["absent_terms"]:
            hits = [s["section_id"] for s in secs if t.lower() in s["section_text"].lower()]
            if hits:
                bad_absent.append(f"{cid}:'{t}' in {hits}")
            absent_hits[t] = len(hits)
        m = SOURCE_RE.search(j["grounded_answer"])
        if not m or (m.group(1) != "none" and not set(m.group(1).split("; ")) <= set(ev_ids)):
            bad_source.append(cid)

        ranking = rank_pages(c["question_text"])
        exp = c["expected_page_id"]
        exp_rank = next((i + 1 for i, sid in enumerate(ranking) if sid.split("#")[0] == exp), None) if exp else None
        rows.append({
            "complaint_id": cid,
            "topic": c["topic"],
            "answer_disputed": c["answer_disputed"],
            "expected_page_id": exp,
            "expected_page_bm25_rank": exp_rank if exp_rank else "",
            "bm25_top3_for_question": "; ".join(ranking[:3]),
            "ai_verdict": j["ai_verdict"],
            "customer_verdict": j["customer_verdict"],
            "root_cause": j["root_cause"],
            "flags": ";".join(j["flags"]),
            "evidence_section_ids": "; ".join(dict.fromkeys(ev_ids)),
            "evidence_quotes": " || ".join(f"{e['section_id']}: \"{e['quote']}\"" for e in j["evidence"]),
            "terms_on_no_page": "; ".join(j["absent_terms"]),
            "note": j["note"],
            "grounded_answer": j["grounded_answer"],
            "question_text": c["question_text"],
            "reported_ai_answer": c["reported_ai_answer"],
            "customer_complaint_summary": c["customer_complaint_summary"],
        })

    check("verdict and root-cause values are from the fixed lists", not bad_vocab, str(bad_vocab))
    check("every evidence quote is verbatim in its cited section", not bad_quote, str(bad_quote))
    check("every 'not on any page' term matches zero sections", not bad_absent, "; ".join(bad_absent))
    check("every grounded answer ends with a valid Source line citing its own evidence", not bad_source, str(bad_source))

    with open(OUT / "complaint_trace.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    write_md(rows)
    print(f"\n{sum(results)}/{len(results)} checks passed; wrote output/complaint_trace.csv and .md")
    sys.exit(0 if all(results) else 1)


def write_md(rows):
    C = lambda k: Counter(r[k] for r in rows)
    flags = Counter(f for r in rows for f in r["flags"].split(";") if f)
    ranked = [r for r in rows if r["expected_page_id"]]
    top3 = sum(1 for r in ranked if r["expected_page_bm25_rank"] and int(r["expected_page_bm25_rank"]) <= 3)
    L = ["# Complaint trace (25 complaints)", "",
         "Traced against `output/sections.csv` (cleaned sections), not the raw export. "
         "Generated by `scripts/trace_complaints.py` from `scripts/trace_judgments.json`; every quote below is "
         "checked to be verbatim in its section, and every 'on no page' term is checked to match zero sections.", "",
         "## Summary", "",
         "| AI answer vs pages | Count |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(C("ai_verdict").items())]
    L += ["", "| Customer claim vs pages | Count |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(C("customer_verdict").items())]
    L += ["", "| Root cause | Count |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(C("root_cause").items())]
    L += ["", "| Flag | Count |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(flags.items())]
    L += ["", f"Retrieval signal: for {top3} of {len(ranked)} complaints with an expected page, a plain BM25 "
          "keyword search ranks that page in the top 3 for the question.", "",
          "## Per complaint", ""]
    for r in rows:
        L += [f"### {r['complaint_id']} ({r['topic']}, disputed: {r['answer_disputed']})", "",
              f"- **Question:** {r['question_text']}",
              f"- **AI answer:** {r['reported_ai_answer']}",
              f"- **Complaint:** {r['customer_complaint_summary']}",
              f"- **Expected page:** {r['expected_page_id'] or '(none)'}; BM25 rank {r['expected_page_bm25_rank'] or '-'}; top 3: {r['bm25_top3_for_question']}",
              f"- **AI answer vs pages:** {r['ai_verdict']} | **customer claim:** {r['customer_verdict']} | **root cause:** {r['root_cause']}"
              + (f" | flags: {r['flags']}" if r['flags'] else ""),
              f"- **Evidence:** {r['evidence_quotes']}"]
        if r["terms_on_no_page"]:
            L.append(f"- **On no page:** {r['terms_on_no_page']}")
        L += [f"- **Note:** {r['note']}", "", "Answer the pages support:", "", "```", r["grounded_answer"], "```", ""]
    (OUT / "complaint_trace.md").write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    main()
