# Build prompt: LLM judge and failure table

## Part 1: what the judge reads for each of the 25 traces

Build a judge in `agent/judge_answers.py` that checks every answer from the
agent run, labels each wrong answer with the step that broke, and writes a
failure table to `runs/`. Judge the agent's answers in `runs/run_record.csv`,
not the original AI answers in the complaints file.

### The 25 traces to judge
All 25, including the 4 complaints with `answer_disputed` = no (CMP-004,
CMP-011, CMP-017, CMP-023): "not disputed" does not mean "correct". Load the
rows from `runs/run_record.csv` in file order; this table is for reference.

| complaint_id | trace_id | status | cited_section_ids |
|---|---|---|---|
| CMP-001 | `a5c83c53c7918e88e687b267b8d4ba60` | answered | PG-099#1; PG-002#1; PG-100#1; PG-001#1 |
| CMP-002 | `d6dbaa67dee8fbfd73c63043bed513dc` | answered | PG-097#1 |
| CMP-003 | `d3d6acef6de4dddd1c2a49435064375e` | not_in_docs | - |
| CMP-004 | `ee833f90250407447a07aa4d611c140a` | answered | PG-056#1; PG-111#1 |
| CMP-005 | `8a84aa80cac79bf70016df62b0bf7ad7` | answered | PG-050#1 |
| CMP-006 | `96d04ca35f4c89d40b88ff79802f1154` | blocked | - |
| CMP-007 | `245118e7d8d10461fbdb68b91d6c8be9` | answered | PG-062#1; PG-031#1 |
| CMP-008 | `00102c1ae4521a5ce7e1fa2a23f77ebc` | answered | PG-065#1; PG-115#1 |
| CMP-009 | `eb62327657f6b86542d305acff190a61` | answered | PG-067#1 |
| CMP-010 | `06b3fa28072bc3015eca7bdfe3a0fb5f` | answered | PG-120#1 |
| CMP-011 | `534e12cb34ab97cb584c0c89d605b78f` | answered | PG-073#1; PG-037#1 |
| CMP-012 | `60c4230528315352cb1b390e0e9a7dfb` | answered | PG-055#1; PG-079#1 |
| CMP-013 | `e07445e7b278382dfeee18286e19519c` | not_in_docs | - |
| CMP-014 | `f77c03dd85567e09f07c82381fcc8bae` | answered | PG-083#1 |
| CMP-015 | `5a28fe9af1dc86db991beaa52282e39e` | answered | PG-010#1 |
| CMP-016 | `116777d015a34d8de02fe0bc43f3740f` | not_in_docs | - |
| CMP-017 | `00af0744b0d50c36803fcd1290ba9423` | answered | PG-003#1 |
| CMP-018 | `d5ecacb1e8ec5dec645d252ae8be1b68` | not_in_docs | - |
| CMP-019 | `bd878eb19f7948d5c7d3d4c6c1164ac5` | answered | PG-027#1 |
| CMP-020 | `2cffaedddc8a4127d88a646102bf79ca` | not_in_docs | - |
| CMP-021 | `cd486f75f2112ead8f4c3eb3b84ef297` | answered | PG-092#1 |
| CMP-022 | `1126cbb5e3fa40637f5f2db947f47199` | blocked | - |
| CMP-023 | `9389d199802890a1b1a9e0c41c8a3117` | answered | PG-023#1 |
| CMP-024 | `2ef5ac76d2ba39ee550e5042b20ee38d` | error | - |
| CMP-025 | `e0b4254147e06ce239b59f15470672db` | error | - |

### For each trace, read these inputs

**From Phoenix (local, `http://localhost:6006`, project `notion-ai-answer-tracing`),
by `trace_id`:**
- The `retrieve_sections` span: every retrieved `section_id` with its score,
  in rank order. Check it matches `retrieved_section_ids` in the run record;
  if it does not, stop and report the mismatch.
- The `generate_answer` span: the raw model output. Use it for rows with
  status `blocked`, so the judge sees what the model actually said, not the
  "Blocked by citation check" placeholder. Blocked rows have an empty
  `cited_section_ids` in the run record, so take their cited IDs from the raw
  output's `Source:` text (and from IDs in its body if the Source line is
  malformed). For `error` rows, read the span's
  error status (e.g. HTTP 429); there is no output to judge.
- Read spans with the Phoenix client. Do not re-run the agent or call the
  agent's model.

**From `runs/run_record.csv`:** `question_text`, `answer`, `status`,
`cited_section_ids`, `retrieved_section_ids`, `citation_check`,
`block_reason`, `trace_id`.

**From `output/sections.csv`:** the full `section_text` and `flags` of
- every cited section (what the answer pointed to),
- every retrieved section, and
- every expected section from the reference below.

**From `scripts/judge_gold.json` (the reference):** for each complaint,
`answerable` (does any page answer it?) and `need` (groups of sections that
contain the answer; retrieval is complete only if at least one section from
every group was retrieved).

**From `scripts/trace_judgments.json`:** `grounded_answer`, the reference
answer the pages support, as written in the complaint trace.

### What the judge model sees, and what stays in code
- The judge model gets, per trace: the question, the answer under review (or
  the raw output for a blocked row), the text of the cited sections, the text
  of the expected sections, and the reference answer.
- The judge model does not get `reported_ai_answer`,
  `customer_complaint_summary`, `expected_page_id` or `answer_disputed` from
  the complaints file. They describe the original AI, not this agent, and
  would bias the verdict.
- Code, not the judge model, decides whether retrieval was complete, by
  comparing retrieved IDs with `need`. The model judges content only.

### Do not modify
`data/original/`, `output/`, `scripts/` (except reading), `agent/run_agent.py`,
and `runs/run_record.csv`. `python scripts/verify.py` must still print 14/14
PASS afterwards.

## Part 2: judge model, prompt and output format

### Model and call settings
- Use a different model from the agent, so the agent never grades itself. The
  agent used `nvidia/nemotron-3-ultra-550b-a55b:free`; use
  `meta/muse-ember-1.1:free` for the judge, through OpenRouter with
  `get_openrouter_key()` from `scripts/config.py`. If it is unavailable, pick
  another free model from a different provider than NVIDIA, and record the
  exact model ID on every row.
- `temperature` 0, `max_tokens` 4000 (reasoning models spend tokens before
  answering; 600 left the agent's answers empty).
- One judge call per trace, at most 23 calls: rows with status `error` have no
  answer and are not sent.
- Space calls 4 seconds apart. Free models allow a limited number of requests
  per day: if a call fails (e.g. HTTP 429), record `judge_status` = `error`
  for that row and continue. Save results after every row, and on a rerun skip
  rows already judged successfully, so a quota stop loses nothing. Never retry
  a call within one run.
- Never print, log or trace the key or request headers.

### Judge prompt (use this text)
System message:

```
You check answers written by a support assistant for a company's Notion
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
citations), use {"section_id": "none", "quote": ""}.
```

User message, per trace:

```
Question: <question_text>

Answer under review:
<answer, or the raw model output for a blocked row>

CITED sections:
[<section_id>] (flags: <flags>)
<section_text>
... (or "none")

EXPECTED sections:
[<section_id>] (flags: <flags>)
<section_text>
... (or "none: no page answers this question")

REFERENCE answer:
<grounded_answer>
```

### Check every judge reply in code
- It parses as one JSON object with exactly these six keys, and each value
  uses only the allowed words.
- `evidence.section_id` is one of the cited or expected sections for that row
  (or `none`), and `evidence.quote` appears word for word in that section's
  `section_text`. The judge is held to the same citation rule as the agent.
- Each item in `unsupported_claims` appears in the answer under review.
- A reply that fails any check gets `judge_status` = `invalid` with the
  reason, and its verdict is not used. Do not call the model again for it in
  the same run.
- Store the raw judge reply alongside the parsed fields in
  `runs/judge_results.csv`, one row per complaint, with `judge_status`,
  `judge_model_id` and `judge_trace_id`.
## Part 3: labelling rules (applied in code, in this order)

Every row gets exactly one `failure_step`. Apply the rules top to bottom and
stop at the first that matches. The judge model's verdict feeds these rules;
code makes the call.

**Definitions**
- `retrieval_complete`: the question is answerable and, for every group in
  `need`, at least one section in that group was retrieved. Not defined
  (empty) when `answerable` is false.
- `wrong`: the judge said `correctness` is `partially_correct` or `incorrect`,
  or `faithful_to_cited` is `no`.

**Rules**

| # | Condition | `failure_step` | Meaning |
|---|---|---|---|
| 1 | status `error` | `pipeline` | The model call failed (e.g. HTTP 429); there is no answer to judge. |
| 2 | `judge_status` is `error` or `invalid` | `not_judged` | The judge could not give a usable verdict; rerun the judge for this row. |
| 3 | status `blocked`, `block_reason` is about the `Source:` line format, and the raw output is not `wrong` | `generation`, `format_only` = yes, `block_correct` = yes | The model broke the required format; the content was fine, and the block was right (e.g. CMP-022: "Source: none" at the end of a sentence). |
| 4 | status `blocked`, `block_reason` is a quote not found verbatim, and the quote does match its cited section once punctuation at the quote's ends is ignored | `block_correct` = no. If the raw output is not `wrong`: `citation_check`. If it is `wrong`: label by rules 5–8 and add `citation_check` to `also_broken`. | The checker's reason was a false positive (e.g. CMP-006's comma inside a quote), whatever else went wrong. If retrieval was also incomplete on a `citation_check` row, add `retrieval` to `also_broken`. |
| 4b | any other `blocked` row | `block_correct` = yes; label by rules 5–8 | The block reason was a real rule violation; label the underlying content failure, if any. |
| 5 | answerable, `retrieval_complete` is false, and `wrong` | `retrieval` | The section with the answer never reached the model. |
| 6 | answerable, `retrieval_complete` is true, and `wrong` | `generation` | The model had the right section and still got it wrong. |
| 7 | not answerable, and `wrong` | `generation` | No page answers it, so there was nothing to retrieve; the model invented or misstated facts instead of saying the docs don't cover it. |
| 8 | none of the above | `none` | Correct and faithful. For an unanswerable question, set `docs_gap` = yes. |

`block_correct` depends only on whether the block reason was a real rule
violation, never on whether the content was right. It is empty for rows that
were not blocked.

**Extra columns that make each label checkable**
- `missing_sections`: for a `retrieval` label, the `need` groups with no
  retrieved section (e.g. CMP-004: `PG-094#1 | PG-078#1`).
- `also_broken`: a second failing step when two broke (e.g. `retrieval` on a
  `citation_check` row, or `generation` when the answer also invents a fact
  beyond what retrieval missed, shown by `faithful_to_cited` = `no`).
- `format_only`: yes for a `generation` row where the judge found the content
  correct and only the `Source:` line format failed (e.g. CMP-022). These
  are fixed in the prompt or parser, not in retrieval or the model's facts.

**Confirming a retrieval label (optional, needs quota)**
For each `retrieval` row, a single replay may confirm it: send the agent's
original prompt from the `generate_answer` span with the first missing
section in place of the lowest-scored retrieved section, same model,
temperature 0, and judge the new answer the same way. Record
`replay_confirms` = yes if it becomes `correct`, no if not. Trace each replay
as its own trace in the judge's Phoenix project. Skip this if quota is low;
leave `replay_confirms` empty rather than guess.
## Part 4: judge tracing, failure table and checks

### Trace the judge in Phoenix
- Start Phoenix before the first judge call and check `/healthz`; if it is
  not reachable, stop and judge nothing.
- Use a separate project, `notion-ai-answer-judge`, so the agent's 25 traces
  stay exactly as they are.
- One trace per judged complaint: a root `CHAIN` span `judge_answer` with one
  child `LLM` span `judge_call`. On the root, record `complaint_id`, the
  agent's `trace_id` (as `agent_trace_id`), the verdict fields, `judge_status`
  and `failure_step`. Each optional replay is its own trace, `replay_answer`.
- Flush the tracer before exiting. Never put the key or headers in a span.

### Output files (CSV only)
- `runs/judge_results.csv`: one row per complaint, the judge's parsed
  verdict, raw reply, `judge_status`, `judge_model_id`, `judge_trace_id`.
- `runs/failure_table.csv`: one row per complaint, in run-record order, with
  these columns:

| Column | Content |
|---|---|
| `complaint_id` | from the run record |
| `answer_disputed` | from the complaints file (for reporting only; never sent to the judge) |
| `agent_status` | `answered`, `not_in_docs`, `blocked` or `error` |
| `failure_step` | `none`, `retrieval`, `generation`, `citation_check`, `pipeline` or `not_judged` |
| `also_broken` | a second failing step, or empty |
| `format_only` | yes / empty |
| `block_correct` | yes / no / empty |
| `docs_gap` | yes if no page answers the question |
| `answerable` | from `scripts/judge_gold.json` |
| `retrieval_complete` | yes / no / empty |
| `missing_sections` | `need` groups with nothing retrieved |
| `retrieved_section_ids` | from the run record |
| `cited_section_ids` | from the run record, or parsed from the raw output for blocked rows |
| `faithful_to_cited` | judge |
| `correctness` | judge |
| `missed_facts` | judge, `; `-separated |
| `unsupported_claims` | judge, `; `-separated |
| `evidence` | `<section_id>: "<quote>"` from the judge, checked verbatim |
| `judge_reason` | judge's one sentence |
| `replay_confirms` | yes / no / empty |
| `agent_trace_id` | the agent's trace for this answer |
| `judge_trace_id` | the judge's trace for this verdict |
| `judge_model_id` | exact model ID |

- `runs/failure_table.md`: a readable version for people. First a summary:
  count per `failure_step`, how many wrong answers had incomplete retrieval
  versus complete retrieval, and the false-positive blocks. Then one short
  block per row whose `failure_step` is not `none`, with the question, the
  answer, the step that broke, the missing or misused section, the evidence
  quote, and both trace IDs. End with the list of `none` rows, marking which
  are docs gaps.

### Checks to print at the end (PASS/FAIL)
- 25 rows in `runs/failure_table.csv`, one per complaint, in run-record order.
- Every `failure_step` is from the fixed list, and every row follows the
  rules in Part 3 (re-derive the label in the check and compare).
- Every `retrieval` row has non-empty `missing_sections`; every `generation`
  row on an answerable question has `retrieval_complete` = yes.
- Every `evidence` quote appears word for word in the named section.
- Every `agent_trace_id` exists in Phoenix project
  `notion-ai-answer-tracing`, and every non-empty `judge_trace_id` exists in
  `notion-ai-answer-judge`.
- Rows with `judge_status` other than `ok` are listed, so they can be rerun.
- No key, header or environment value appears in any file in `runs/`.
- `python scripts/verify.py` still prints 14/14 PASS.

Stop after the run. Print the summary counts, the Phoenix address for both
projects, and the rows that still need judging. Do not commit.
