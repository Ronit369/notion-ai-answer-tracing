#!/usr/bin/env python3
"""Export the agent's Phoenix spans to runs/agent_spans.json.

The agent's traces live in the local Phoenix database on the machine that ran
it. This snapshot lets agent/judge_answers.py run on any machine. Each entry
holds what the judge reads from Phoenix: the retrieval span's ranked sections
and scores, and the model span's prompt messages, raw output and status.
"""
import json
import sys
from pathlib import Path

from phoenix.client import Client

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runs" / "agent_spans.json"
PHOENIX_URL = "http://localhost:6006"
PROJECT = "notion-ai-answer-tracing"


def main():
    df = Client(base_url=PHOENIX_URL).spans.get_spans_dataframe(project_identifier=PROJECT, limit=10000)
    traces = {}
    for tid, g in df.groupby("context.trace_id"):
        kinds = sorted(g["span_kind"])
        if kinds != ["CHAIN", "LLM", "RETRIEVER"]:
            sys.exit(f"trace {tid} has spans {kinds}, expected one CHAIN, one LLM, one RETRIEVER")
        root = g[g["span_kind"] == "CHAIN"].iloc[0]
        ret = g[g["span_kind"] == "RETRIEVER"].iloc[0]
        llm = g[g["span_kind"] == "LLM"].iloc[0]
        out = llm.get("attributes.output.value")
        traces[tid] = {
            "complaint_id": root["attributes.complaint_id"],
            "retrieved": [{"section_id": d["document.id"], "score": d["document.score"]}
                          for d in ret["attributes.retrieval.documents"]],
            "llm_model": llm["attributes.llm.model_name"],
            "llm_status": llm["status_code"],
            "llm_status_message": llm["status_message"] or "",
            "llm_input_messages": json.loads(llm["attributes.input.value"]),
            "llm_output": out if isinstance(out, str) else "",
        }
    OUT.write_text(json.dumps({"project": PROJECT, "traces": dict(sorted(traces.items(), key=lambda kv: kv[1]["complaint_id"]))},
                              indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"exported {len(traces)} traces to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
