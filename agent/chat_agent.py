#!/usr/bin/env python3
"""Answer one typed question for the chat page, traced in Phoenix.

Built from CHAT_PAGE_PROMPT.md on top of agent/run_agent.py: retrieval (BM25,
top 5), the model call and the citation check are imported from it, so the
chat page answers exactly the way the tested agent does. One change, recorded
as PROMPT_VERSION: a section may be cited only if it answers the question.

`answer(question_text)` is used by both the chat server and the acceptance run.
"""
import csv
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_agent as base  # noqa: E402  (retrieval, model call, citation check)
from openinference.semconv.trace import (  # noqa: E402
    DocumentAttributes, MessageAttributes, OpenInferenceSpanKindValues, SpanAttributes)
from opentelemetry.trace import Status, StatusCode  # noqa: E402

PAGES = ROOT / "output" / "pages_clean.csv"
PHOENIX_URL = base.PHOENIX_URL
PROJECT = base.PROJECT
MODEL_ID = base.MODEL_ID
TOP_K = base.TOP_K
PROMPT_VERSION = "chat-v2"
NOT_FOUND = "not found in any page"
MODEL_ERROR = "Error: the model call failed"
SECONDS_BETWEEN_CALLS = base.SECONDS_BETWEEN_CALLS
# Which environment variable holds the OpenRouter key. Default: the project's own key.
# Set CHAT_KEY_ENV to another variable name (e.g. OPENROUTER_JUDGE_API_KEY) to use a
# different account. Only the variable name is ever traced or printed, never its value.
KEY_ENV = os.environ.get("CHAT_KEY_ENV", "OPENROUTER_API_KEY")

# The agent's system prompt with rule 3 changed: no "close" sections.
OLD_RULE_3 = ("3. If the sections do not answer the question, say the docs don't cover it. "
              "If one section is close, name it and list it in the Source line.")
NEW_RULE_3 = ("3. Cite a section only if it answers the question. If no section answers it, say the docs "
              "don't cover it, name no section, and put \"Source: none\" alone on its own last line, "
              "not at the end of a sentence.")
if OLD_RULE_3 not in base.SYSTEM_PROMPT:
    raise SystemExit("run_agent.SYSTEM_PROMPT changed; update chat_agent.py rule 3")
SYSTEM_PROMPT = base.SYSTEM_PROMPT.replace(OLD_RULE_3, NEW_RULE_3)

# chat-v1 run: 6 of 7 not-found answers ended "...don't cover it. Source: none" on the
# same line, so the citation check blocked a correct reply. Only that exact case is
# moved to its own line; a Source line that names sections is never touched, and the
# citation check itself is unchanged.
_INLINE_NONE = re.compile(r"^(.*\S)[ \t]+(Source: none)[ \t]*$", re.S)


def place_source_none(raw):
    """Return (text, moved): put a trailing inline 'Source: none' on its own last line."""
    lines = raw.strip().split("\n")
    m = _INLINE_NONE.match(lines[-1])
    if not m or "Source:" in m.group(1):
        return raw, False
    return "\n".join(lines[:-1] + [m.group(1), m.group(2)]), True

_lock = threading.Lock()
_state = {"tracer": None, "provider": None, "bm25": None, "pages": None, "sections": None,
          "project_id": None, "last_call": 0.0}


def chat_key():
    key = os.environ.get(KEY_ENV, "").strip()
    if not key and sys.platform == "win32":  # a newly set user variable, without a restart
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                key = str(winreg.QueryValueEx(k, KEY_ENV)[0]).strip()
        except OSError:
            key = ""
    if not key:
        raise SystemExit(f"{KEY_ENV} is not set; nothing was answered.")
    return key


def call_model(messages):
    """Same request as run_agent.call_model, with the key from KEY_ENV."""
    body = {"model": MODEL_ID, "messages": messages, "temperature": 0, "max_tokens": base.MAX_TOKENS}
    req = urllib.request.Request(
        base.OPENROUTER_BASE_URL + "/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + chat_key(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def phoenix_project_id():
    with urllib.request.urlopen(PHOENIX_URL + "/v1/projects", timeout=10) as r:
        for p in json.load(r)["data"]:
            if p["name"] == PROJECT:
                return p["id"]
    raise SystemExit(f"Phoenix project {PROJECT!r} not found")


def trace_url(trace_id):
    return f"{PHOENIX_URL}/projects/{_state['project_id']}/traces/{trace_id}"


def setup():
    """Start tracing and load data once. Refuses to start without Phoenix."""
    if _state["tracer"]:
        return
    if not base.phoenix_reachable():
        raise SystemExit(f"Phoenix is not reachable at {PHOENIX_URL}. Start it with `phoenix serve` first.")
    chat_key()  # fail early if missing; value never printed
    from phoenix.otel import register
    provider = register(project_name=PROJECT, endpoint=PHOENIX_URL + "/v1/traces",
                        batch=False, auto_instrument=False, verbose=False)
    sections = base.read_csv(base.SECTIONS)
    with open(PAGES, newline="", encoding="utf-8") as f:
        pages = {p["page_id"]: p for p in csv.DictReader(f)}
    _state.update(tracer=provider.get_tracer("notion-ai-chat-page"), provider=provider,
                  bm25=base.BM25(sections), pages=pages,
                  sections={s["section_id"]: s for s in sections}, project_id=phoenix_project_id())


def page_info(page_id):
    p = _state["pages"][page_id]
    return {"page_id": page_id, "page_title": p["page_title"], "workspace": p["workspace"],
            "page_type": p["page_type"], "page_url": p["page_url"]}


def answer(question_text, source="chat_page"):
    """Answer one question exactly as typed. Returns what the page shows."""
    setup()
    with _lock:  # one model call at a time, spaced like the agent run
        wait = SECONDS_BETWEEN_CALLS - (time.monotonic() - _state["last_call"])
        if wait > 0:
            time.sleep(wait)
        try:
            return _answer(question_text, source)
        finally:
            _state["last_call"] = time.monotonic()
            _state["provider"].force_flush()


def _answer(q, source):
    tracer, K = _state["tracer"], SpanAttributes
    asked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with tracer.start_as_current_span("answer_question") as root:
        trace_id = format(root.get_span_context().trace_id, "032x")
        root.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.CHAIN.value)
        root.set_attribute(K.INPUT_VALUE, q)
        root.set_attribute("source", source)
        root.set_attribute("prompt_version", PROMPT_VERSION)
        root.set_attribute("key_env", KEY_ENV)

        with tracer.start_as_current_span("retrieve_sections") as rs:
            rs.set_attribute(K.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.RETRIEVER.value)
            rs.set_attribute(K.INPUT_VALUE, q)
            retrieved = _state["bm25"].search(q, TOP_K)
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
            ls.set_attribute(K.LLM_INVOCATION_PARAMETERS, json.dumps({"temperature": 0, "max_tokens": base.MAX_TOKENS}))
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
            except Exception as e:  # message type only, never headers
                error = f"model call failed: {type(e).__name__}"
            if error:
                ls.set_status(Status(StatusCode.ERROR, error))

        cited, reason, moved = [], "", False
        if raw:
            raw, moved = place_source_none(raw)
        root.set_attribute("source_none_moved", moved)
        if error:
            status, reply, reason = "error", MODEL_ERROR, error
        elif not raw:
            status, reply, reason = "error", MODEL_ERROR, "model returned an empty answer"
        else:
            ok, reason, cited = base.check_citations(raw, retrieved)
            if not ok:
                status, reply, cited = "blocked", NOT_FOUND, []
            elif not cited:
                status, reply = "not_found", NOT_FOUND
            else:
                status = "answered"
                reply = "\n".join(raw.strip().split("\n")[:-1]).strip()  # drop the Source line

        root.set_attribute("status", status)
        root.set_attribute("citation_check", "fail" if status == "blocked" else ("pass" if raw else "n/a"))
        root.set_attribute("block_reason", reason if status == "blocked" else "")
        root.set_attribute(K.OUTPUT_VALUE, reply)
        if status in ("blocked", "error"):
            root.set_status(Status(StatusCode.ERROR, reason))

    pages, seen = [], set()
    for sid in cited:
        pid = _state["sections"][sid]["page_id"]
        if pid not in seen:
            seen.add(pid)
            pages.append({**page_info(pid), "section_ids": [x for x in cited if x.startswith(pid + "#")]})
    return {"question_text": q, "reply": reply, "status": status, "reason": reason if status != "answered" else "",
            "cited_section_ids": cited, "cited_pages": pages,
            "retrieved_section_ids": [s["section_id"] for s, _ in retrieved],
            "trace_id": trace_id, "trace_url": trace_url(trace_id), "asked_at": asked_at,
            "model_id": MODEL_ID, "prompt_version": PROMPT_VERSION, "key_env": KEY_ENV}
