#!/usr/bin/env python3
"""Run the nine chat-page acceptance questions (CHAT_PAGE_PROMPT.md, part 4).

Sends each sheet question through chat_agent.answer(), the same function the
chat page uses, writes runs/acceptance_record.csv and prints checks.
matches_sheet is a mechanical check against the sheet only; reviewers judge
answer quality.
"""
import csv
import os
import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat_agent  # noqa: E402

ROOT = chat_agent.ROOT
SHEET = ROOT / "data" / "acceptance" / "Chat Page Acceptance Questions (Ingrid Solheim).xlsx"
RECORD = ROOT / "runs" / "acceptance_record.csv"
COLS = ["question_id", "question_text", "reply", "status", "cited_section_ids", "cited_page_ids",
        "cited_page_titles", "cited_workspaces", "cited_page_types", "expected_behaviour",
        "expected_workspace", "expected_page_type", "matches_sheet", "mismatch_reason",
        "trace_id", "trace_url", "confirmed_by"]


def read_sheet(path):
    """Read the first worksheet with the standard library (no openpyxl needed)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    t = "{%s}t" % ns["m"]
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(x.text or "" for x in si.iter(t))
                      for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns)]
        rows = []
        for row in ET.fromstring(z.read("xl/worksheets/sheet1.xml")).iter("{%s}row" % ns["m"]):
            vals = {}
            for c in row.findall("m:c", ns):
                col = re.match(r"[A-Z]+", c.get("r")).group(0)
                v = c.find("m:v", ns)
                if c.get("t") == "s":
                    vals[col] = shared[int(v.text)]
                elif c.get("t") == "inlineStr":
                    vals[col] = "".join(x.text or "" for x in c.iter(t))
                else:
                    vals[col] = v.text if v is not None else ""
            rows.append(vals)
    header = rows[0]
    return [{header[k]: r.get(k, "") for k in header} for r in rows[1:]]


def match(q, a):
    exp = q["Expected Behaviour"]
    if exp == "not found in any page":
        if a["reply"] != chat_agent.NOT_FOUND:
            return "no", f"reply is not exactly '{chat_agent.NOT_FOUND}' (status {a['status']})"
        if a["cited_pages"]:
            return "no", "a page is cited"
        return "yes", ""
    if exp == "cites a real page_id":
        if not a["cited_pages"]:
            return "no", f"no page cited (status {a['status']})"
        ok = [p for p in a["cited_pages"] if p["workspace"] == q["Expected Workspace"]
              and p["page_type"] == q["Expected Page Type"]]
        if not ok:
            got = ", ".join(f"{p['page_id']} {p['workspace']}/{p['page_type']}" for p in a["cited_pages"])
            return "no", f"no cited page is {q['Expected Workspace']}/{q['Expected Page Type']} (cited {got})"
        return "yes", ""
    return "no", f"unknown expected behaviour {exp!r}"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    qs = read_sheet(SHEET)
    chat_agent.setup()
    rows, answers = [], []
    keep = {}
    if "--only-errors" in sys.argv and RECORD.exists():  # rerun just the rows whose model call failed
        keep = {r["question_id"]: r for r in csv.DictReader(open(RECORD, newline="", encoding="utf-8"))
                if r["status"] != "error"}
    for q in qs:
        if q["Question ID"] in keep:
            rows.append(keep[q["Question ID"]])
            print(f"{q['Question ID']}  kept from the last run ({keep[q['Question ID']]['status']})")
            continue
        a = chat_agent.answer(q["Question Text"], source="acceptance_run")
        m, why = match(q, a)
        answers.append(a)
        pages = a["cited_pages"]
        rows.append({
            "question_id": q["Question ID"], "question_text": q["Question Text"], "reply": a["reply"],
            "status": a["status"], "cited_section_ids": "; ".join(a["cited_section_ids"]),
            "cited_page_ids": "; ".join(p["page_id"] for p in pages),
            "cited_page_titles": "; ".join(p["page_title"] for p in pages),
            "cited_workspaces": "; ".join(p["workspace"] for p in pages),
            "cited_page_types": "; ".join(p["page_type"] for p in pages),
            "expected_behaviour": q["Expected Behaviour"], "expected_workspace": q["Expected Workspace"],
            "expected_page_type": q["Expected Page Type"], "matches_sheet": m,
            "mismatch_reason": "; ".join(filter(None, [a["reason"] if a["status"] in ("blocked", "error") else "", why])),
            "trace_id": a["trace_id"], "trace_url": a["trace_url"], "confirmed_by": q["Confirmed By"]})
        print(f"{q['Question ID']}  {a['status']:9}  matches_sheet {m:3}  "
              f"{rows[-1]['cited_page_ids'] or '-':14}  trace {a['trace_id']}" + (f"  ({why})" if why else ""))

    RECORD.parent.mkdir(exist_ok=True)
    with open(RECORD, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    print(f"\nWrote {RECORD.relative_to(ROOT)}  (key from {chat_agent.KEY_ENV})\n")
    ok = checks(qs, rows)
    print(f"\nChat page:  http://127.0.0.1:8765  (start it with .venv/Scripts/python agent/chat_server.py)")
    print(f"Phoenix:    {chat_agent.PHOENIX_URL}/projects/{chat_agent._state['project_id']}  (project: {chat_agent.PROJECT})")
    print("\nmatches_sheet, AQ-00 first:")
    for r in sorted(rows, key=lambda r: r["question_id"] != "AQ-00"):
        print(f"  {r['question_id']}  {r['matches_sheet']:3}  {r['reply'][:90]!r}")
    sys.exit(0 if ok else 1)


def checks(qs, rows):
    from phoenix.client import Client
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))

    disk = list(csv.DictReader(open(RECORD, newline="", encoding="utf-8")))
    check("9 rows, in sheet order, question text identical to the sheet",
          len(disk) == 9 and [r["question_id"] for r in disk] == [q["Question ID"] for q in qs]
          and [r["question_text"] for r in disk] == [q["Question Text"] for q in qs])
    df = Client(base_url=chat_agent.PHOENIX_URL).spans.get_spans_dataframe(
        project_identifier=chat_agent.PROJECT, limit=10000)
    bad_shape, bad_input = [], []
    for r in disk:
        g = df[df["context.trace_id"] == r["trace_id"]]
        roots = g[g["parent_id"].isna()]
        if (len(g) != 3 or len(roots) != 1 or sorted(g["span_kind"]) != ["CHAIN", "LLM", "RETRIEVER"]
                or set(g[g["parent_id"].notna()]["parent_id"]) != set(roots["context.span_id"])):
            bad_shape.append(r["question_id"])
        elif roots.iloc[0]["attributes.input.value"] != r["question_text"]:
            bad_input.append(r["question_id"])
    check("every trace exists with one root, one retriever span and one LLM span", not bad_shape, str(bad_shape))
    check("every trace's input is the question exactly as in the sheet", not bad_input, str(bad_input))
    bad = [r["question_id"] for r in disk if r["reply"] == chat_agent.NOT_FOUND and r["cited_page_ids"]]
    bad += [r["question_id"] for r in disk if r["status"] in ("not_found", "blocked")
            and (re.search(r"\d|PG-|Section", r["reply"]) or r["reply"] != chat_agent.NOT_FOUND)]
    check("not-found replies are exactly the phrase, with no page, digit or 'Section'", not bad, str(bad))
    key = chat_agent.chat_key()
    leak = []
    for p in [RECORD, *(ROOT / "agent").glob("chat_*.py"), ROOT / "agent" / "run_acceptance.py"]:
        txt = p.read_text(encoding="utf-8")
        if (key and key in txt) or re.search(r"sk-or-v1-[A-Za-z0-9]{10,}", txt):
            leak.append(p.name)
    check("no key in the record or the new code", not leak, str(leak))
    v = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "verify.py")], capture_output=True, text=True)
    check("scripts/verify.py still prints 14/14 PASS", "14/14 checks passed" in v.stdout, v.stdout[-200:])
    print(f"INFO  matches_sheet: {sum(r['matches_sheet'] == 'yes' for r in disk)}/9")
    return all(results)


if __name__ == "__main__":
    main()
