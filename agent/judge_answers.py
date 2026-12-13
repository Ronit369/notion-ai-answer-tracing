#!/usr/bin/env python3
"""LLM judge and failure table for the 25 agent answers. Built from JUDGE_PROMPT.md.

For each complaint: read the agent's spans (retrieved sections, raw model
output), ask a second model whether the answer is faithful to the sections it
cited and correct against the expected sections, check that reply in code,
then label the step that broke with fixed rules (Part 3). The judge model
judges content only; code decides retrieval completeness and the label.

Key: read from the environment variable OPENROUTER_JUDGE_API_KEY (falls back
to the Windows user environment, so a newly set variable works without a
restart). It is never printed, logged, traced or written to a file.

Usage:
  python agent/judge_answers.py              judge rows not yet judged, then build the table
  python agent/judge_answers.py --selftest   check the labelling rules with fixed verdicts, no model calls
  python agent/judge_answers.py --table-only build the table from runs/judge_results.csv, no model calls
"""
import csv
import json
import os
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
sys.path.insert(0, str(ROOT / "agent"))

RUN_RECORD = ROOT / "runs" / "run_record.csv"
SPANS = ROOT / "runs" / "agent_spans.json"
SECTIONS = ROOT / "output" / "sections.csv"
COMPLAINTS = ROOT / "data" / "original" / "AI Answer Complaint Questions (25 complaints).csv"
GOLD = ROOT / "scripts" / "judge_gold.json"
TRACE_JUDGMENTS = ROOT / "scripts" / "trace_judgments.json"
RESULTS = ROOT / "runs" / "judge_results.csv"
TABLE_CSV = ROOT / "runs" / "failure_table.csv"
TABLE_MD = ROOT / "runs" / "failure_table.md"

PHOENIX_URL = "http://localhost:6006"
AGENT_PROJECT = "notion-ai-answer-tracing"
JUDGE_PROJECT = "notion-ai-answer-judge"
KEY_VAR = "OPENROUTER_JUDGE_API_KEY"
BASE_URL = "https://openrouter.ai/api/v1"
AGENT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "meta/muse-ember-1.1:free")
MAX_TOKENS = int(os.environ.get("JUDGE_MAX_TOKENS", "4000"))  # raise only for a row that ends with finish_reason "length"
SECONDS_BETWEEN_CALLS = 4

ID = r"PG-\d{3}#[1-9]\d*"
ID_RE = re.compile(ID)
QUOTE_RE = re.compile(r"\"([^\"]+)\"|“([^”]+)”")
STEPS = ["none", "retrieval", "generation", "citation_check", "pipeline", "not_judged"]
VERDICT_KEYS = {"faithful_to_cited", "unsupported_claims", "correctness", "missed_facts", "evidence", "reason"}

SYSTEM_PROMPT = """You check answers written by a support assistant for a company's Notion
workspace. Judge only from the sections and the reference answer given to you.
Do not use outside knowledge.

You get: the question, the answer under review, the CITED sections (the ones
the answer pointed to), the EXPECTED sections (the ones that actually contain
the answer, or none if no page answers the question), and a REFERENCE answer
written from the expected sections.

Decide two things:

1. faithful_to_cited: Is every factual claim in the answer stated in the CITED
   sections? Saying "the docs don't cover X" is not a factual claim.
   "yes" = all claims are in the cited sections. "no" = at least one claim is
   not. "no_citations" = the answer cites no section.

2. correctness, compared with the EXPECTED sections and the REFERENCE answer:
   "correct" = gives the key facts and contradicts nothing. If the reference
   says no page answers the question, the answer is correct only if it says the
   docs don't cover it and states no invented facts.
   "partially_correct" = some key facts right, but it misses or wrongly denies
   another key fact (for example, says "the docs don't say" when the expected
   sections do say).
   "incorrect" = contradicts the expected sections, or states facts that no
   section supports.

Return only a JSON object, with no other text, in exactly this shape:
{"faithful_to_cited": "yes" | "no" | "no_citations",
 "unsupported_claims": ["claim copied from the answer", ...],
 "correctness": "correct" | "partially_correct" | "incorrect",
 "missed_facts": ["fact from the expected sections the answer missed or denied", ...],
 "evidence": {"section_id": "PG-000#1", "quote": "exact words from that section"},
 "reason": "one sentence"}

"evidence" must quote words exactly as they appear in one of the cited or
expected sections. If no section applies (no expected sections and no
citations), use {"section_id": "none", "quote": ""}."""

RESULT_COLS = ["complaint_id", "agent_trace_id", "judge_status", "judge_error", "faithful_to_cited",
               "unsupported_claims", "correctness", "missed_facts", "evidence_section_id", "evidence_quote",
               "judge_reason", "raw_reply", "judge_model_id", "judge_trace_id", "judged_at"]
TABLE_COLS = ["complaint_id", "answer_disputed", "agent_status", "failure_step", "also_broken", "format_only",
              "block_correct", "docs_gap", "answerable", "retrieval_complete", "missing_sections",
              "retrieved_section_ids", "cited_section_ids", "faithful_to_cited", "correctness", "missed_facts",
              "unsupported_claims", "evidence", "judge_reason", "replay_confirms", "agent_trace_id",
              "judge_trace_id", "judge_model_id", "review_note"]


# ---------- inputs ----------

def read_csv(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(p, cols, rows):
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def loose(s):
    return norm(s).lower().strip(" \t,.;:!?'\"“”‘’")


def load_inputs():
    sections = {s["section_id"]: s for s in read_csv(SECTIONS)}
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    tj = json.loads(TRACE_JUDGMENTS.read_text(encoding="utf-8"))
    disputed = {c["complaint_id"]: c["answer_disputed"] for c in read_csv(COMPLAINTS)}
    spans = json.loads(SPANS.read_text(encoding="utf-8"))["traces"]
    rows = []
    for r in read_csv(RUN_RECORD):
        sp = spans.get(r["trace_id"])
        if sp is None or sp["complaint_id"] != r["complaint_id"]:
            sys.exit(f"{r['complaint_id']}: trace {r['trace_id']} missing from {SPANS.name}")
        span_ids = [d["section_id"] for d in sp["retrieved"]]
        if span_ids != r["retrieved_section_ids"].split("; "):
            sys.exit(f"{r['complaint_id']}: retrieval span {span_ids} does not match the run record")
        under_review = sp["llm_output"] if r["status"] == "blocked" else r["answer"]
        if r["status"] == "blocked":
            cited = cited_from_raw(under_review)
        else:
            cited = [x for x in r["cited_section_ids"].split("; ") if x]
        g = gold[r["complaint_id"]]
        expected = sorted({s for grp in g["need"] for s in grp})
        rows.append({**r, "under_review": under_review, "cited": cited, "retrieved": span_ids,
                     "answerable": g["answerable"], "need": g["need"], "expected": expected,
                     "reference": reference_text(tj[r["complaint_id"]]["grounded_answer"]),
                     "answer_disputed": disputed[r["complaint_id"]],
                     "review_note": g.get("review_note", ""),
                     "llm_status_message": sp["llm_status_message"]})
    return rows, sections


def reference_text(grounded):
    """The reference answer without its Source line: the expected sections are given separately,
    and on unanswerable questions that line names only the nearest page, which contradicts
    'no page answers this question'."""
    return "\n".join(l for l in grounded.strip().split("\n") if not l.startswith("Source:")).strip()


def cited_from_raw(raw):
    """Cited IDs of a blocked answer: its Source text, or IDs in its body if that is malformed."""
    m = re.search(rf"Source:\s*((?:{ID}(?:\s*;\s*)?)+)", raw)
    return ID_RE.findall(m.group(1)) if m else sorted(set(ID_RE.findall(raw)), key=raw.index)


# ---------- judge call ----------

def judge_key():
    key = os.environ.get(KEY_VAR, "").strip()
    if not key and sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                key = str(winreg.QueryValueEx(k, KEY_VAR)[0]).strip()
        except OSError:
            key = ""
    if not key:
        sys.exit(f"{KEY_VAR} is not set. The account owner creates a key at https://openrouter.ai/keys "
                 f"and sets it as a user environment variable named {KEY_VAR}. Nothing was judged.")
    return key


def section_block(ids, sections, empty):
    if not ids:
        return empty
    return "\n\n".join(f"[{i}]" + (f" (flags: {sections[i]['flags']})" if sections[i]["flags"] else "")
                       + f"\n{sections[i]['section_text']}" for i in ids if i in sections)


def judge_messages(row, sections):
    user = (f"Question: {row['question_text']}\n\n"
            f"Answer under review:\n{row['under_review']}\n\n"
            f"CITED sections:\n{section_block(row['cited'], sections, 'none')}\n\n"
            f"EXPECTED sections:\n{section_block(row['expected'], sections, 'none: no page answers this question')}\n\n"
            f"REFERENCE answer:\n{row['reference']}")
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def call_judge(messages, key):
    body = {"model": JUDGE_MODEL, "messages": messages, "temperature": 0, "max_tokens": MAX_TOKENS}
    req = urllib.request.Request(BASE_URL + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def check_reply(raw, row, sections):
    """Parse and check one judge reply. Returns (verdict, problem)."""
    text = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        v = json.loads(text)
    except json.JSONDecodeError:
        return None, "reply is not a JSON object"
    if not isinstance(v, dict) or set(v) != VERDICT_KEYS:
        return None, f"keys are {sorted(v) if isinstance(v, dict) else type(v).__name__}, expected the six fixed keys"
    if v["faithful_to_cited"] not in ("yes", "no", "no_citations"):
        return None, f"faithful_to_cited is {v['faithful_to_cited']!r}"
    if v["correctness"] not in ("correct", "partially_correct", "incorrect"):
        return None, f"correctness is {v['correctness']!r}"
    for k in ("unsupported_claims", "missed_facts"):
        if not isinstance(v[k], list) or not all(isinstance(x, str) for x in v[k]):
            return None, f"{k} is not a list of strings"
    ev = v["evidence"]
    if not isinstance(ev, dict) or set(ev) != {"section_id", "quote"}:
        return None, "evidence is not {section_id, quote}"
    allowed = set(row["cited"]) | set(row["expected"])
    if ev["section_id"] == "none":
        if allowed or ev["quote"]:
            return None, "evidence is 'none' although sections were given"
    elif ev["section_id"] not in allowed:
        return None, f"evidence section {ev['section_id']} is neither cited nor expected"
    elif not ev["quote"] or norm(ev["quote"]) not in norm(sections[ev["section_id"]]["section_text"]):
        return None, f"evidence quote is not word for word in {ev['section_id']}"
    answer = loose(row["under_review"])
    for c in v["unsupported_claims"]:
        if loose(c) not in answer:
            return None, f"unsupported claim not found in the answer: {c[:60]!r}"
    return v, ""


def judge_all(rows, sections):
    from openinference.semconv.trace import MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes
    from opentelemetry.trace import Status, StatusCode
    from phoenix.otel import register

    if not phoenix_reachable():
        sys.exit(f"Phoenix is not reachable at {PHOENIX_URL}. Start it with `phoenix serve` and rerun. Nothing was judged.")
    key = judge_key()
    provider = register(project_name=JUDGE_PROJECT, endpoint=PHOENIX_URL + "/v1/traces",
                        batch=False, auto_instrument=False, verbose=False)
    tracer = provider.get_tracer("notion-ai-answer-judge")
    K = SpanAttributes

    done = {r["complaint_id"]: r for r in read_csv(RESULTS)} if RESULTS.exists() else {}
    calls = 0
    for row in rows:
        cid = row["complaint_id"]
        if done.get(cid, {}).get("judge_status") in ("ok", "skipped"):
            continue
        if row["status"] == "error":
            done[cid] = {"complaint_id": cid, "agent_trace_id": row["trace_id"], "judge_status": "skipped",
                         "judge_error": "agent model call failed; no answer to judge"}
            save_results(rows, done)
            continue
        if calls:
            time.sleep(SECONDS_BETWEEN_CALLS)
        calls += 1
        messages = judge_messages(row, sections)
        raw, problem, verdict, problem_hint = "", "", None, "judge returned an empty reply"
        with tracer.start_as_current_span("judge_answer") as root:
            judge_tid = format(root.get_span_context().trace_id, "032x")
            root.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.CHAIN.value)
            root.set_attribute(K.INPUT_VALUE, row["under_review"])
            root.set_attribute("complaint_id", cid)
            root.set_attribute("agent_trace_id", row["trace_id"])
            with tracer.start_as_current_span("judge_call") as ls:
                ls.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.LLM.value)
                ls.set_attribute(K.LLM_MODEL_NAME, JUDGE_MODEL)
                ls.set_attribute(K.LLM_PROVIDER, "openrouter")
                ls.set_attribute(K.LLM_INVOCATION_PARAMETERS, json.dumps({"temperature": 0, "max_tokens": MAX_TOKENS}))
                ls.set_attribute(K.INPUT_VALUE, json.dumps(messages))
                for i, m in enumerate(messages):
                    ls.set_attribute(f"{K.LLM_INPUT_MESSAGES}.{i}.{MessageAttributes.MESSAGE_ROLE}", m["role"])
                    ls.set_attribute(f"{K.LLM_INPUT_MESSAGES}.{i}.{MessageAttributes.MESSAGE_CONTENT}", m["content"])
                try:
                    d = call_judge(messages, key)
                    raw = (d["choices"][0]["message"].get("content") or "").strip()
                    finish = d["choices"][0].get("finish_reason") or ""
                    ls.set_attribute("finish_reason", finish)
                    if not raw:
                        problem_hint = f"judge returned an empty reply (finish_reason: {finish or 'none'})"
                    ls.set_attribute(K.OUTPUT_VALUE, raw)
                    ls.set_attribute(f"{K.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_ROLE}", "assistant")
                    ls.set_attribute(f"{K.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_CONTENT}", raw)
                except urllib.error.HTTPError as e:
                    problem = f"judge call failed: HTTP {e.code}"
                except Exception as e:  # message type only, never headers
                    problem = f"judge call failed: {type(e).__name__}"
                if problem:
                    ls.set_status(Status(StatusCode.ERROR, problem))
            status = "error" if problem else "ok"
            if not problem:
                verdict, problem = check_reply(raw, row, sections) if raw else (None, problem_hint)
                status = "ok" if verdict else "invalid"
            label = classify(row, verdict if status == "ok" else None, status)
            root.set_attribute("judge_status", status)
            root.set_attribute("failure_step", label["failure_step"])
            if verdict:
                root.set_attribute("faithful_to_cited", verdict["faithful_to_cited"])
                root.set_attribute("correctness", verdict["correctness"])
            root.set_attribute(K.OUTPUT_VALUE, raw or problem)
            if problem:
                root.set_status(Status(StatusCode.ERROR, problem))
        v = verdict or {}
        ev = v.get("evidence") or {}
        done[cid] = {"complaint_id": cid, "agent_trace_id": row["trace_id"], "judge_status": status,
                     "judge_error": problem, "faithful_to_cited": v.get("faithful_to_cited", ""),
                     "unsupported_claims": json.dumps(v.get("unsupported_claims", []), ensure_ascii=False) if v else "",
                     "correctness": v.get("correctness", ""),
                     "missed_facts": json.dumps(v.get("missed_facts", []), ensure_ascii=False) if v else "",
                     "evidence_section_id": ev.get("section_id", ""), "evidence_quote": ev.get("quote", ""),
                     "judge_reason": v.get("reason", ""), "raw_reply": raw, "judge_model_id": JUDGE_MODEL,
                     "judge_trace_id": judge_tid,
                     "judged_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        save_results(rows, done)
        print(f"{cid}  judge {status:7}  {v.get('correctness', '-'):17}  faithful {v.get('faithful_to_cited', '-'):12}"
              f"  -> {label['failure_step']}" + (f"  ({problem})" if problem else ""))
    provider.force_flush()
    return done


def save_results(rows, done):
    order = [r["complaint_id"] for r in rows]
    write_csv(RESULTS, RESULT_COLS, [{c: done[i].get(c, "") for c in RESULT_COLS} for i in order if i in done])


def phoenix_reachable():
    try:
        with urllib.request.urlopen(PHOENIX_URL + "/healthz", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


# ---------- labelling rules (JUDGE_PROMPT.md Part 3) ----------

def is_wrong(v):
    return v["correctness"] in ("partially_correct", "incorrect") or v["faithful_to_cited"] == "no"


def retrieval_facts(row):
    if not row["answerable"]:
        return "", []
    missing = [g for g in row["need"] if not set(g) & set(row["retrieved"])]
    return ("no" if missing else "yes"), missing


def punctuation_false_positive(row, sections):
    """A quote the checker rejected that matches its cited sections once end punctuation is ignored."""
    text = norm(" ".join(sections[c]["section_text"] for c in row["cited"] if c in sections))
    hit = False
    for a, b in QUOTE_RE.findall(row["under_review"]):
        q = norm(a or b)
        if q in text:
            continue
        if q.strip(" ,.;:!?") and q.strip(" ,.;:!?") in text:
            hit = True
        else:
            return False  # a quote that really is not in the sections
    return hit


def classify(row, verdict, judge_status, sections=None):
    sections = sections or SECTION_CACHE
    rc, missing = retrieval_facts(row)
    out = {"failure_step": "", "also_broken": "", "format_only": "", "block_correct": "",
           "docs_gap": "" if row["answerable"] else "yes", "retrieval_complete": rc,
           "missing_sections": "; ".join(" | ".join(g) for g in missing)}
    if row["status"] == "error":
        out["failure_step"] = "pipeline"
        return out
    if judge_status != "ok" or verdict is None:
        out["failure_step"] = "not_judged"
        return out
    wrong = is_wrong(verdict)
    if row["status"] == "blocked":
        reason = row["block_reason"]
        if "'Source:' line" in reason:  # rule 3: format violation, the block was right
            out["block_correct"] = "yes"
            if not wrong:
                out.update(failure_step="generation", format_only="yes")
                return out
        elif reason.startswith("quoted text not found verbatim") and punctuation_false_positive(row, sections):
            out["block_correct"] = "no"  # rule 4: checker false positive
            if not wrong:
                out["failure_step"] = "citation_check"
                if rc == "no":
                    out["also_broken"] = "retrieval"
                return out
            out["also_broken"] = "citation_check"
        else:
            out["block_correct"] = "yes"  # rule 4b
    if not wrong:  # rule 8
        out["failure_step"] = "none"
        return out
    if row["answerable"]:  # rules 5 and 6
        out["failure_step"] = "retrieval" if rc == "no" else "generation"
        if rc == "no" and verdict["faithful_to_cited"] == "no":
            out["also_broken"] = "; ".join(filter(None, [out["also_broken"], "generation"]))
    else:  # rule 7
        out["failure_step"] = "generation"
    return out


SECTION_CACHE = {}


# ---------- failure table ----------

def build_table(rows, results):
    table = []
    for row in rows:
        res = results.get(row["complaint_id"], {})
        verdict = None
        if res.get("judge_status") == "ok":
            verdict = {"faithful_to_cited": res["faithful_to_cited"], "correctness": res["correctness"]}
        lab = classify(row, verdict, res.get("judge_status", "") if row["status"] != "error" else "skipped")
        ev = (f"{res['evidence_section_id']}: \"{res['evidence_quote']}\""
              if res.get("evidence_section_id") and res["evidence_section_id"] != "none" else "")
        table.append({
            "complaint_id": row["complaint_id"], "answer_disputed": row["answer_disputed"],
            "agent_status": row["status"], **{k: lab[k] for k in ("failure_step", "also_broken", "format_only",
                                                                   "block_correct", "docs_gap")},
            "answerable": "yes" if row["answerable"] else "no", "retrieval_complete": lab["retrieval_complete"],
            "missing_sections": lab["missing_sections"], "retrieved_section_ids": "; ".join(row["retrieved"]),
            "cited_section_ids": "; ".join(row["cited"]),
            "faithful_to_cited": res.get("faithful_to_cited", ""), "correctness": res.get("correctness", ""),
            "missed_facts": "; ".join(json.loads(res["missed_facts"])) if res.get("missed_facts") else "",
            "unsupported_claims": "; ".join(json.loads(res["unsupported_claims"])) if res.get("unsupported_claims") else "",
            "evidence": ev, "judge_reason": res.get("judge_reason", ""), "replay_confirms": "",
            "agent_trace_id": row["trace_id"], "judge_trace_id": res.get("judge_trace_id", ""),
            "judge_model_id": res.get("judge_model_id", ""), "review_note": row["review_note"],
        })
    write_csv(TABLE_CSV, TABLE_COLS, table)
    write_md(rows, table)
    return table


def write_md(rows, table):
    by_id = {r["complaint_id"]: r for r in rows}
    steps = Counter(t["failure_step"] for t in table)
    wrong = [t for t in table if t["failure_step"] in ("retrieval", "generation")]
    L = ["# Failure table: which step broke for each answer", "",
         f"Judge model: `{next((t['judge_model_id'] for t in table if t['judge_model_id']), 'not run')}`  |  "
         f"agent model: `{AGENT_MODEL}`  |  rows: {len(table)}", "",
         "## Summary", "", "| failure_step | count |", "|---|---|"]
    L += [f"| {s} | {steps.get(s, 0)} |" for s in STEPS]
    L += ["", f"- Wrong answers with incomplete retrieval: "
          f"{sum(t['retrieval_complete'] == 'no' for t in wrong)}; with complete retrieval: "
          f"{sum(t['retrieval_complete'] == 'yes' for t in wrong)}; on questions no page answers: "
          f"{sum(t['answerable'] == 'no' for t in wrong)}",
          f"- Blocks: correct {sum(t['block_correct'] == 'yes' for t in table)}, "
          f"false positive {sum(t['block_correct'] == 'no' for t in table)}", "",
          "## Overview", "",
          "| complaint | disputed | agent status | failure step | also broken | retrieval complete | missing sections | correctness | faithful |",
          "|---|---|---|---|---|---|---|---|---|"]
    for t in table:
        L.append(f"| {t['complaint_id']} | {t['answer_disputed']} | {t['agent_status']} | **{t['failure_step']}**"
                 f"{' (format only)' if t['format_only'] else ''} | {t['also_broken'] or '-'} | "
                 f"{t['retrieval_complete'] or 'n/a'} | {t['missing_sections'].replace(' | ', ' or ') or '-'} | {t['correctness'] or '-'} | "
                 f"{t['faithful_to_cited'] or '-'} |")
    L += ["", "## Rows where a step broke", ""]
    for t in table:
        if t["failure_step"] == "none":
            continue
        r = by_id[t["complaint_id"]]
        L += [f"### {t['complaint_id']}: {t['failure_step']}" + (f" (+ {t['also_broken']})" if t["also_broken"] else ""), "",
              f"- Question: {r['question_text']}",
              f"- Answer judged: {norm(r['under_review']) or r['answer']}",
              f"- Retrieved: {t['retrieved_section_ids']}  |  cited: {t['cited_section_ids'] or '-'}"]
        if t["missing_sections"]:
            L.append(f"- Missing from retrieval: {t['missing_sections']}")
        if r["status"] == "blocked":
            L.append(f"- Block reason: {r['block_reason']}  |  block correct: {t['block_correct']}")
        if r["status"] == "error":
            L.append(f"- Model call: {r['llm_status_message'] or r['answer']}")
        if t["missed_facts"]:
            L.append(f"- Missed or denied: {t['missed_facts']}")
        if t["unsupported_claims"]:
            L.append(f"- Unsupported claims: {t['unsupported_claims']}")
        if t["evidence"]:
            L.append(f"- Evidence: {t['evidence']}")
        if t["judge_reason"]:
            L.append(f"- Judge: {t['judge_reason']}")
        if t["review_note"]:
            L.append(f"- **Review note:** {t['review_note']}")
        L += [f"- Agent trace: `{t['agent_trace_id']}`" + (f"  |  judge trace: `{t['judge_trace_id']}`" if t["judge_trace_id"] else ""), ""]
    L += ["## Rows with no failure", ""]
    L += [f"- {t['complaint_id']}" + (" (docs gap: no page answers it)" if t["docs_gap"] else "")
          for t in table if t["failure_step"] == "none"]
    L += ["", f"Open traces: {PHOENIX_URL}/projects (agent: `{AGENT_PROJECT}`, judge: `{JUDGE_PROJECT}`)", ""]
    TABLE_MD.write_text("\n".join(L), encoding="utf-8", newline="\n")


# ---------- checks ----------

def end_checks(rows, table, results, sections, check_phoenix=True):
    ok_all = []

    def check(name, ok, detail=""):
        ok_all.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))

    disk = read_csv(TABLE_CSV)
    check("25 rows in runs/failure_table.csv, in run-record order",
          len(disk) == 25 and [t["complaint_id"] for t in disk] == [r["complaint_id"] for r in rows])
    bad = [t["complaint_id"] for t in disk if t["failure_step"] not in STEPS]
    check("every failure_step is from the fixed list", not bad, str(bad))
    redo = []
    for r, t in zip(rows, disk):
        res = results.get(r["complaint_id"], {})
        v = {"faithful_to_cited": res["faithful_to_cited"], "correctness": res["correctness"]} \
            if res.get("judge_status") == "ok" else None
        if classify(r, v, res.get("judge_status", "skipped"))["failure_step"] != t["failure_step"]:
            redo.append(r["complaint_id"])
    check("every label re-derives from the Part 3 rules", not redo, str(redo))
    bad = [t["complaint_id"] for t in disk if t["failure_step"] == "retrieval" and not t["missing_sections"]]
    bad += [t["complaint_id"] for t in disk if t["failure_step"] == "generation" and t["answerable"] == "yes"
            and t["retrieval_complete"] != "yes"]
    check("retrieval rows list missing sections; generation rows on answerable questions had complete retrieval",
          not bad, str(bad))
    bad = []
    for t in disk:
        res = results.get(t["complaint_id"], {})
        sid = res.get("evidence_section_id", "")
        if sid and sid != "none" and norm(res["evidence_quote"]) not in norm(sections[sid]["section_text"]):
            bad.append(t["complaint_id"])
    check("every evidence quote is word for word in its section", not bad, str(bad))
    if check_phoenix and phoenix_reachable():
        from phoenix.client import Client
        c = Client(base_url=PHOENIX_URL)
        agent_t = set(c.spans.get_spans_dataframe(project_identifier=AGENT_PROJECT, limit=10000)["context.trace_id"])
        try:
            judge_t = set(c.spans.get_spans_dataframe(project_identifier=JUDGE_PROJECT, limit=10000)["context.trace_id"])
        except Exception:
            judge_t = set()
        miss = [t["complaint_id"] for t in disk if t["agent_trace_id"] not in agent_t]
        miss += [t["complaint_id"] for t in disk if t["judge_trace_id"] and t["judge_trace_id"] not in judge_t]
        check("every agent and judge trace ID exists in Phoenix", not miss, str(miss))
    else:
        print("SKIP  trace IDs in Phoenix (Phoenix not reachable)")
    pending = [t["complaint_id"] for t in disk if t["failure_step"] == "not_judged"]
    print(f"INFO  rows still to judge: {', '.join(pending) if pending else 'none'}")
    secret = os.environ.get(KEY_VAR, "")
    leak = []
    for p in (RESULTS, TABLE_CSV, TABLE_MD):
        if p.exists():
            txt = p.read_text(encoding="utf-8")
            if "Bearer " in txt or re.search(r"sk-or-v1-[A-Za-z0-9]{10,}", txt) or (secret and secret in txt):
                leak.append(p.name)
    check("no key or header in any judge output file", not leak, str(leak))
    v = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "verify.py")], capture_output=True, text=True)
    check("scripts/verify.py still prints 14/14 PASS", "14/14 checks passed" in v.stdout, v.stdout[-200:])
    return all(ok_all)


# ---------- self-test: fixed verdicts, no model calls ----------

def selftest(rows):
    ok = lambda c, f="yes": {"correctness": c, "faithful_to_cited": f}
    cases = {  # complaint: (verdict, expected failure_step, extra expectations)
        "CMP-004": (ok("partially_correct"), "retrieval", {"missing_sections": "PG-094#1 | PG-078#1"}),
        "CMP-011": (ok("correct"), "none", {"docs_gap": "yes"}),
        "CMP-017": (ok("correct"), "none", {"retrieval_complete": "yes"}),
        "CMP-023": (ok("correct"), "none", {"docs_gap": "yes"}),
        "CMP-022": (ok("correct", "no_citations"), "generation", {"format_only": "yes", "block_correct": "yes"}),
        "CMP-024": (None, "pipeline", {}),
        "CMP-025": (None, "pipeline", {}),
    }
    by = {r["complaint_id"]: r for r in rows}
    passed = True
    for cid, (v, step, extra) in cases.items():
        got = classify(by[cid], v, "ok" if v else "skipped")
        good = got["failure_step"] == step and all(got[k] == x for k, x in extra.items())
        passed &= good
        print(f"{'PASS' if good else 'FAIL'}  {cid}: {got['failure_step']}  {extra if good else got}")
    r6 = by["CMP-006"]
    fp = punctuation_false_positive(r6, SECTION_CACHE)
    for v, step, also in ((ok("correct"), "citation_check", "retrieval"),
                          (ok("partially_correct"), "retrieval", "citation_check")):
        got = classify(r6, v, "ok")
        good = fp and got["failure_step"] == step and got["also_broken"] == also and got["block_correct"] == "no"
        passed &= good
        print(f"{'PASS' if good else 'FAIL'}  CMP-006 ({v['correctness']}): {got['failure_step']} + {got['also_broken']}"
              f"  block_correct={got['block_correct']}")
    got = classify(by["CMP-001"], ok("incorrect"), "ok")
    good = got["failure_step"] == "generation" and got["retrieval_complete"] == "yes"
    passed &= good
    print(f"{'PASS' if good else 'FAIL'}  CMP-001 (incorrect, PG-002 retrieved): {got['failure_step']}")
    got = classify(by["CMP-002"], ok("incorrect", "no"), "ok")
    good = got["failure_step"] == "generation" and got["docs_gap"] == "yes"
    passed &= good
    print(f"{'PASS' if good else 'FAIL'}  CMP-002 (unanswerable, states facts): {got['failure_step']}")
    got = classify(by["CMP-005"], None, "error")
    good = got["failure_step"] == "not_judged"
    passed &= good
    print(f"{'PASS' if good else 'FAIL'}  CMP-005 (judge call failed): {got['failure_step']}")
    # reply checks
    r4 = by["CMP-004"]
    good_reply = json.dumps({"faithful_to_cited": "yes", "unsupported_claims": [], "correctness": "partially_correct",
                             "missed_facts": ["guests do not use a full seat"],
                             "evidence": {"section_id": "PG-056#1", "quote": sections_quote("PG-056#1")},
                             "reason": "Misses that guests are not paid seats."})
    for name, raw, want in (("valid reply accepted", "```json\n" + good_reply + "\n```", True),
                            ("invented evidence quote rejected", good_reply.replace(sections_quote("PG-056#1"), "Guests are free"), False),
                            ("extra key rejected", good_reply[:-1] + ', "score": 5}', False),
                            ("prose reply rejected", "The answer is partially correct.", False)):
        v, prob = check_reply(raw, r4, SECTION_CACHE)
        good = (v is not None) == want
        passed &= good
        print(f"{'PASS' if good else 'FAIL'}  reply check: {name}" + (f" ({prob})" if prob and not good else ""))
    return passed


def sections_quote(sid):
    return " ".join(norm(SECTION_CACHE[sid]["section_text"]).split(" ")[:6])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    rows, sections = load_inputs()
    SECTION_CACHE.update(sections)
    if "--selftest" in sys.argv:
        sys.exit(0 if selftest(rows) else 1)
    if "--table-only" not in sys.argv:
        print(f"Judge model: {JUDGE_MODEL}  |  Phoenix: {PHOENIX_URL}  (project: {JUDGE_PROJECT})")
        judge_all(rows, sections)
    results = {r["complaint_id"]: r for r in read_csv(RESULTS)} if RESULTS.exists() else {}
    table = build_table(rows, results)
    print("\nfailure_step: " + ", ".join(f"{s} {n}" for s, n in Counter(t["failure_step"] for t in table).items()))
    print(f"Wrote {TABLE_CSV.relative_to(ROOT)} and {TABLE_MD.relative_to(ROOT)}\n")
    ok = end_checks(rows, table, results, sections)
    print(f"\nOpen the traces: {PHOENIX_URL}/projects  (agent: {AGENT_PROJECT}, judge: {JUDGE_PROJECT})")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
