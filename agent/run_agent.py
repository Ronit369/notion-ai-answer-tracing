#!/usr/bin/env python3
"""Answer the 25 complaint questions from the cleaned sections, with Phoenix
tracing and the citation rule enforced in code. Built from BUILD_PROMPT.md.

Per question: one trace = root CHAIN span `answer_question` with exactly two
children, RETRIEVER `retrieve_sections` and LLM `generate_answer`. No retries.

Writes runs/run_record.csv. Never writes the API key anywhere.
"""
import csv
import json
import math
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from config import OPENROUTER_BASE_URL, get_openrouter_key  # noqa: E402

from openinference.semconv.trace import (  # noqa: E402
    DocumentAttributes, MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes)
from opentelemetry.trace import Status, StatusCode  # noqa: E402
from phoenix.otel import register  # noqa: E402

SECTIONS = ROOT / "output" / "sections.csv"
COMPLAINTS = ROOT / "data" / "original" / "AI Answer Complaint Questions (25 complaints).csv"
RUN_RECORD = ROOT / "runs" / "run_record.csv"

PHOENIX_URL = "http://localhost:6006"
PROJECT = "notion-ai-answer-tracing"
MODEL_ID = "nvidia/nemotron-3-ultra-550b-a55b:free"
TOP_K = 5
SECONDS_BETWEEN_CALLS = 4  # stay under the free-tier request rate; never a retry
MAX_TOKENS = 4000  # reasoning model: hidden reasoning counts toward this, so 600 left answers empty

COLUMNS = ["complaint_id", "question_text", "answer", "status", "cited_section_ids",
           "cited_page_ids", "retrieved_section_ids", "citation_check", "block_reason",
           "trace_id", "model_id", "started_at"]

ID = r"PG-\d{3}#[1-9]\d*"
SOURCE_RE = re.compile(rf"^Source: (none|{ID}(?:; {ID})*)$")
ID_RE = re.compile(ID)
QUOTE_RE = re.compile(r"\"([^\"]+)\"|“([^”]+)”")
CLAUSE_RE = re.compile(r"\b(?:Section|Clause|Article)\s+\d+(?:\.\d+)*", re.I)
BLOCKED = "Blocked by citation check"

SYSTEM_PROMPT = """You answer questions about a company's Notion workspace using ONLY the sections given to you. Each section is labelled with its ID, such as [PG-003#1].

Rules:
1. Cite sections only by their ID, in the form PG-003#1. Never cite clause or section numbers such as "Section 7.3".
2. Only state what the given sections say. If you quote, copy the words exactly, inside double quotes.
3. If the sections do not answer the question, say the docs don't cover it. If one section is close, name it and list it in the Source line.
4. End with exactly one final line, and nothing after it: "Source: <id>" or "Source: <id>; <id>" listing the sections you used, or "Source: none" if no section supports the answer.

If sections disagree, say so instead of choosing one. If a section is marked truncated, do not complete its missing text. Keep the answer under 80 words, before the Source line."""

STOP = set("a an the to for of and on in with from is are be can do does we our i my it if what who how "
           "when where which any all only by at or as not no yes".split())


def read_csv(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def tok(t):
    return [w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP]


class BM25:
    def __init__(self, sections):
        self.sections = sections
        self.docs = [tok(s["section_text"]) for s in sections]
        self.tfs = [Counter(d) for d in self.docs]
        self.n = len(self.docs)
        self.avg = sum(map(len, self.docs)) / self.n
        self.df = Counter(w for d in self.docs for w in set(d))

    def search(self, query, k):
        q = tok(query)
        scored = []
        for i, tf in enumerate(self.tfs):
            s = sum(math.log(1 + (self.n - self.df[w] + .5) / (self.df[w] + .5)) * tf[w] * 2.2 /
                    (tf[w] + 1.2 * (.25 + .75 * len(self.docs[i]) / self.avg)) for w in q if w in tf)
            scored.append((-s, i))
        scored.sort()
        return [(self.sections[i], -neg) for neg, i in scored[:k]]


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def check_citations(answer, retrieved):
    """Return (ok, reason, cited_ids). Enforces the citation rule in code."""
    lines = [l.rstrip() for l in answer.strip().split("\n")]
    m = SOURCE_RE.match(lines[-1]) if lines else None
    if not m:
        return False, "last line is not a valid 'Source:' line", []
    cited = [] if m.group(1) == "none" else m.group(1).split("; ")
    by_id = {s["section_id"]: s for s, _ in retrieved}
    not_retrieved = [c for c in cited if c not in by_id]
    if not_retrieved:
        return False, f"cites sections not retrieved for this question: {', '.join(not_retrieved)}", cited
    body = "\n".join(lines[:-1])
    stray = sorted(set(ID_RE.findall(body)) - set(cited))
    if stray:
        return False, f"body mentions IDs missing from the Source line: {', '.join(stray)}", cited
    cited_text = norm(" ".join(by_id[c]["section_text"] for c in cited))
    for a, b in QUOTE_RE.findall(body):
        q = norm(a or b)
        if q not in cited_text:
            return False, f"quoted text not found verbatim in a cited section: \"{q[:80]}\"", cited
    for clause in CLAUSE_RE.findall(body):
        if clause.lower() not in cited_text.lower():
            return False, f"clause-style reference with no source text: \"{clause}\"", cited
    return True, "", cited


def call_model(messages):
    body = {"model": MODEL_ID, "messages": messages, "temperature": 0, "max_tokens": MAX_TOKENS}
    req = urllib.request.Request(
        OPENROUTER_BASE_URL + "/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + get_openrouter_key(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def phoenix_reachable():
    try:
        with urllib.request.urlopen(PHOENIX_URL + "/healthz", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def answer_one(tracer, bm25, c):
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    q = c["question_text"]
    K = SpanAttributes
    with tracer.start_as_current_span("answer_question") as root:
        trace_id = format(root.get_span_context().trace_id, "032x")
        root.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.CHAIN.value)
        root.set_attribute(K.INPUT_VALUE, q)
        root.set_attribute("complaint_id", c["complaint_id"])

        with tracer.start_as_current_span("retrieve_sections") as rs:
            rs.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.RETRIEVER.value)
            rs.set_attribute(K.INPUT_VALUE, q)
            retrieved = bm25.search(q, TOP_K)
            for i, (s, score) in enumerate(retrieved):
                p = f"{K.RETRIEVAL_DOCUMENTS}.{i}."
                rs.set_attribute(p + DocumentAttributes.DOCUMENT_ID, s["section_id"])
                rs.set_attribute(p + DocumentAttributes.DOCUMENT_CONTENT, s["section_text"])
                rs.set_attribute(p + DocumentAttributes.DOCUMENT_SCORE, round(score, 4))
                rs.set_attribute(p + DocumentAttributes.DOCUMENT_METADATA,
                                 json.dumps({"page_id": s["page_id"], "flags": s["flags"]}))
            rs.set_attribute(K.OUTPUT_VALUE, "; ".join(s["section_id"] for s, _ in retrieved))

        context = "\n\n".join(
            f"[{s['section_id']}]" + (f" (flags: {s['flags']})" if s["flags"] else "") + f"\n{s['section_text']}"
            for s, _ in retrieved)
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Question: {q}\n\nSections:\n\n{context}"}]

        raw, error = "", ""
        with tracer.start_as_current_span("generate_answer") as ls:
            ls.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.LLM.value)
            ls.set_attribute(K.LLM_MODEL_NAME, MODEL_ID)
            ls.set_attribute(K.LLM_PROVIDER, "openrouter")
            ls.set_attribute(K.LLM_INVOCATION_PARAMETERS, json.dumps({"temperature": 0, "max_tokens": MAX_TOKENS}))
            ls.set_attribute(K.INPUT_VALUE, json.dumps(messages))
            for i, m in enumerate(messages):
                ls.set_attribute(f"{K.LLM_INPUT_MESSAGES}.{i}.{MessageAttributes.MESSAGE_ROLE}", m["role"])
                ls.set_attribute(f"{K.LLM_INPUT_MESSAGES}.{i}.{MessageAttributes.MESSAGE_CONTENT}", m["content"])
            try:
                d = call_model(messages)
                raw = (d["choices"][0]["message"].get("content") or "").strip()
                u = d.get("usage") or {}
                for key, attr in (("prompt_tokens", K.LLM_TOKEN_COUNT_PROMPT),
                                  ("completion_tokens", K.LLM_TOKEN_COUNT_COMPLETION),
                                  ("total_tokens", K.LLM_TOKEN_COUNT_TOTAL)):
                    if key in u:
                        ls.set_attribute(attr, u[key])
                ls.set_attribute(f"{K.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_ROLE}", "assistant")
                ls.set_attribute(f"{K.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_CONTENT}", raw)
                ls.set_attribute(K.OUTPUT_VALUE, raw)
            except urllib.error.HTTPError as e:
                error = f"model call failed: HTTP {e.code}"
            except Exception as e:  # network/timeouts; message only, never headers
                error = f"model call failed: {type(e).__name__}"
            if error:
                ls.set_status(Status(StatusCode.ERROR, error))

        if error:
            ok, reason, cited = False, error, []
        elif not raw:
            ok, reason, cited = False, "model returned an empty answer", []
        else:
            ok, reason, cited = check_citations(raw, retrieved)
        if error:
            status = "error"
        elif not ok:
            status = "blocked"
        else:
            status = "not_in_docs" if not cited else "answered"
        answer = raw if ok else (BLOCKED if not error else f"No answer: {error}")

        root.set_attribute("citation_check", "pass" if ok else "fail")
        root.set_attribute("block_reason", reason)
        root.set_attribute("status", status)
        root.set_attribute(K.OUTPUT_VALUE, answer)
        if not ok:
            root.set_status(Status(StatusCode.ERROR, reason))

    return {
        "complaint_id": c["complaint_id"], "question_text": q, "answer": answer, "status": status,
        "cited_section_ids": "; ".join(cited) if ok else "",
        "cited_page_ids": "; ".join(x.split("#")[0] for x in cited) if ok else "",
        "retrieved_section_ids": "; ".join(s["section_id"] for s, _ in retrieved),
        "citation_check": "pass" if ok else "fail", "block_reason": reason,
        "trace_id": trace_id, "model_id": MODEL_ID, "started_at": started,
    }


def end_checks(rows, cmps, sections):
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))

    on_disk = read_csv(RUN_RECORD)
    check("25 rows, one per complaint_id, in CSV order",
          [r["complaint_id"] for r in on_disk] == [c["complaint_id"] for c in cmps] and len(on_disk) == 25)
    tids = [r["trace_id"] for r in on_disk]
    check("every trace_id is 32 hex characters and unique",
          all(re.fullmatch(r"[0-9a-f]{32}", t) for t in tids) and len(set(tids)) == len(tids))
    ids = {s["section_id"] for s in sections}
    bad = [r["complaint_id"] for r in on_disk for x in filter(None, r["cited_section_ids"].split("; "))
           if x not in ids or x not in r["retrieved_section_ids"].split("; ")]
    check("every cited section exists and was retrieved for that question", not bad, str(bad))
    incons = []
    for r in on_disk:
        last = r["answer"].strip().split("\n")[-1]
        if r["status"] == "answered" and not (r["citation_check"] == "pass" and r["cited_section_ids"] and last.startswith("Source: PG-")):
            incons.append(r["complaint_id"])
        if r["status"] == "not_in_docs" and not (r["citation_check"] == "pass" and last == "Source: none"):
            incons.append(r["complaint_id"])
        if r["status"] in ("blocked", "error") and r["citation_check"] != "fail":
            incons.append(r["complaint_id"])
    check("status agrees with citation_check and the Source line", not incons, str(incons))
    text = RUN_RECORD.read_text(encoding="utf-8")
    leak = get_openrouter_key() in text or "Bearer" in text or "OPENROUTER_API_KEY" in text
    check("no key, header or environment value in the run record", not leak)
    v = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "verify.py")], capture_output=True, text=True)
    check("scripts/verify.py still prints 14/14 PASS", "14/14 checks passed" in v.stdout, v.stdout[-200:])
    return all(results)


def main():
    print(f"Phoenix UI: {PHOENIX_URL}  (project: {PROJECT})")
    if not phoenix_reachable():
        raise SystemExit(f"Phoenix is not reachable at {PHOENIX_URL}. Start it with `phoenix serve` and rerun. "
                         "No questions were answered.")
    get_openrouter_key()  # fail early if missing; value never printed
    tracer_provider = register(project_name=PROJECT, endpoint=PHOENIX_URL + "/v1/traces",
                               batch=False, auto_instrument=False, verbose=False)
    tracer = tracer_provider.get_tracer("notion-ai-answer-agent")

    sections = read_csv(SECTIONS)
    cmps = read_csv(COMPLAINTS)
    bm25 = BM25(sections)
    rows = []
    for n, c in enumerate(cmps):
        if n:
            time.sleep(SECONDS_BETWEEN_CALLS)
        r = answer_one(tracer, bm25, c)
        rows.append(r)
        print(f"{r['complaint_id']}  trace {r['trace_id']}  check {r['citation_check']:4}  "
              f"{r['status']:11}  cited: {r['cited_section_ids'] or '-'}"
              + (f"  ({r['block_reason']})" if r["block_reason"] else ""))
    tracer_provider.force_flush()

    RUN_RECORD.parent.mkdir(exist_ok=True)
    with open(RUN_RECORD, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)

    print(f"\nWrote {RUN_RECORD.relative_to(ROOT)}  |  status: "
          + ", ".join(f"{k} {v}" for k, v in sorted(Counter(r['status'] for r in rows).items())))
    ok = end_checks(rows, cmps, sections)
    print(f"\nOpen the traces: {PHOENIX_URL}/projects  (project: {PROJECT})")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
