# Build prompt: chat page on top of the traced answer agent

Build a local chat page where a reviewer types a question and gets an answer
from the traced answer agent, with the cited page and a link to that
question's trace. It must pass the nine acceptance questions in
`Chat Page Acceptance Questions (Ingrid Solheim).xlsx`.

## 1. Sources and what not to touch

- Copy the acceptance sheet unchanged to
  `data/acceptance/Chat Page Acceptance Questions (Ingrid Solheim).xlsx` and
  record its SHA-256 in `data/acceptance.sha256`. Read the questions from
  that copy (standard library zip/XML reading is fine; no new dependency is
  needed for it).
- Answers come only from `output/sections.csv`. Page title, workspace,
  page type and page URL come from `output/pages_clean.csv`, joined on
  `page_id` (page type is not in `sections.csv`).
- Reuse the agent's retrieval (BM25, top 5) and citation check from
  `agent/run_agent.py` by importing them. Do not copy them.
- Do not modify `data/original/`, `output/`, `scripts/`, `agent/run_agent.py`,
  `agent/judge_answers.py`, or anything already in `runs/`.
  `python scripts/verify.py` must still print 14/14 PASS.

## 2. The agent behind the page (`agent/chat_agent.py`)

One function, `answer(question_text)`, used by both the page and the
acceptance run, so the reviewer sees exactly what was tested.

- **Question text exactly as typed.** No trimming, lower-casing or spelling
  fixes before retrieval or in the trace (AQ-06 checks this).
- **Tracing.** One trace per question in the Phoenix project
  `notion-ai-answer-tracing`: a root `CHAIN` span `answer_question` with
  exactly two children, one `RETRIEVER` span `retrieve_sections` and one `LLM`
  span `generate_answer`, as in the agent run. Set `source` = `chat_page` and
  `prompt_version` on the root so these traces are told apart from the 25-run.
  No retries. Never put the key or headers in a span.
- **Model and key.** Same model as the agent run
  (`nvidia/nemotron-3-ultra-550b-a55b:free`), key from `OPENROUTER_API_KEY`
  via `scripts/config.py`. The key stays on the server; it is never sent to
  the browser.
- **One change to the agent's rules.** The agent run allowed naming a "close"
  section when nothing answered. That puts a page next to a not-found reply,
  which fails AQ-00, AQ-04 and AQ-07. In this prompt version: cite a section
  only if it answers the question; otherwise end with `Source: none`. All other
  citation rules stay, including no clause or section numbers and no
  "Section 7.3"-style references.
- **Where `Source: none` goes (chat-v2).** The first acceptance run showed
  the model writing `... the docs don't cover it. Source: none` on one line, so
  the citation check blocked correct not-found replies and the AQ-00 trace
  showed a red Error. Rule 3 now says to put `Source: none` alone on its own
  last line. In code, only that exact trailing `Source: none` is moved to its
  own line before the check; a Source line naming sections is never moved, the
  check is unchanged, the model's own text stays in the model span, and the
  root span records `source_none_moved`.

### What the reply is, by outcome

| Outcome | Reply shown | Cited page |
|---|---|---|
| Passes the citation check and cites sections | the model's answer, without the `Source:` line | shown (below) |
| Passes the check with `Source: none` | exactly `not found in any page` | none |
| Fails the citation check (blocked) | exactly `not found in any page` | none; a separate status label says "blocked by citation check" with the reason |
| Model call fails | `Error: the model call failed` | none |

Never show unchecked model text. The exact not-found reply is the whole
reply: no page name, amount, date, day count or section number around it.

## 3. The chat page

A single local page served by a small Python standard-library server
(`agent/chat_server.py`), bound to `127.0.0.1`, started with one command.
Start Phoenix first and refuse to start if `http://localhost:6006/healthz`
is not reachable.

For each answer the page shows:

1. **The question** exactly as typed.
2. **The reply**, per the table above.
3. **The cited page(s)**, for cited answers only: the page title as a link
   to its `page_url`, with `page_id`, `section_id`, workspace and page type
   next to it (for example `PG-085 · Billing & Plans · faq`), so the reviewer
   can check workspace and type against the sheet.
4. **The trace link**, on every answer, including not-found, blocked and
   error replies. It opens that question's trace in the Phoenix UI. Look up
   the project's ID through the Phoenix client and build the trace URL from
   it; check that the link opens the trace, not just the project.
5. **A status label**: `answered`, `not found`, `blocked` (with reason) or
   `error`.

Keep earlier questions on screen, newest first, so the reviewer can work
through all nine without losing results.

## 4. Acceptance run (`agent/run_acceptance.py`)

Send the nine sheet questions through `answer()` in sheet order, one call
each, 4 seconds apart. Write `runs/acceptance_record.csv` with:
`question_id, question_text, reply, status, cited_section_ids,
cited_page_ids, cited_page_titles, cited_workspaces, cited_page_types,
expected_behaviour, expected_workspace, expected_page_type, matches_sheet,
mismatch_reason, trace_id, trace_url, confirmed_by`.

`matches_sheet` is a mechanical check against the sheet only:
- "not found in any page" rows: the reply is exactly `not found in any page`
  and no page is cited.
- "cites a real page_id" rows: at least one cited page exists in
  `output/pages_clean.csv`, with the expected workspace and page type.
Do not judge answer quality beyond that. The reviewers do that.

Checks to print (PASS/FAIL):
- 9 rows, in sheet order, question text identical to the sheet.
- Every row has a trace ID that exists in `notion-ai-answer-tracing`, with
  exactly one retriever span and one LLM span under one root.
- Every trace's input is the question exactly as in the sheet.
- No not-found reply contains a page ID, digit or "Section".
- No key, header or environment value in any new file.
- `scripts/verify.py` still prints 14/14 PASS.

Print the chat page address, the Phoenix address, and the `matches_sheet`
result per question, AQ-00 first. Take one screenshot of the page showing
AQ-00's reply with its trace link, and one of AQ-00's trace in Phoenix.

Stop there. Do not commit.
