# Build prompt: answer agent over the cleaned Notion sections

## Part 1: sources and questions

Build a small answer agent in this repo that answers each question below using
only the cleaned Notion sections. Put new code in `agent/` and new outputs in
`runs/`.

### The only source: `output/sections.csv`
- 120 sections from 120 pages, made by `scripts/clean_and_split.py` and
  checked by `scripts/verify.py`. Use this file, not the raw export in
  `data/original/`.
- Columns: `section_id, page_id, page_title, workspace, page_url,
  last_edited_at, heading, merged_headings, section_text, body_word_count, flags`.
- `section_id` (e.g. `PG-003#1`) is the unit of retrieval and of citation.
  Retrieve over `section_text`, which already starts with
  "page title > heading".
- Read it with Python's `csv` module (`newline=""`, UTF-8); `section_text`
  holds multi-line quoted fields.
- `flags` matter: `truncated` means the page was cut off in the export, so the
  agent must not complete the missing text. `under_min` and `merged` are
  informational.
- Some pages repeat or contradict each other (see `output/cleaning_report.md`).
  Do not pick a winner; if retrieved sections disagree, say so.

### Do not modify
`data/original/`, `output/`, `scripts/`, and `data/original.sha256`. After the
run, `python scripts/verify.py` must still print 14/14 PASS.

### The questions: all 25 from the complaints file
Source: `data/original/AI Answer Complaint Questions (25 complaints).csv`.
Give the agent only `question_text`. Do not show it `reported_ai_answer`,
`customer_complaint_summary`, `expected_page_id` or `answer_disputed`; those
are for scoring later, and showing them would leak the answers. Keep
`complaint_id` to label each run.

| complaint_id | workspace | question_text |
|---|---|---|
| CMP-001 | Billing & Plans | How many days do we have to request a refund after an annual plan renewal? |
| CMP-002 | Help Center | Does the Slack integration post notifications when someone comments on a page I follow? |
| CMP-003 | Team Policies | How often do we have to rotate API integration tokens under the internal security policy? |
| CMP-004 | Billing & Plans | Are guests counted as paid seats on the Business plan invoice? |
| CMP-005 | Help Center | Who can change guest permissions on a teamspace? |
| CMP-006 | Billing & Plans | If I cancel our Plus subscription today can I get my money back for the remaining months? |
| CMP-007 | Help Center | How do I import pages from Confluence into an existing teamspace? |
| CMP-008 | Team Policies | What is the onboarding checklist for new contractors joining the support team in their first week? |
| CMP-009 | Billing & Plans | Can we switch from monthly to annual billing mid-cycle and is the difference credited? |
| CMP-010 | Help Center | Where do I find the setting to connect Google Drive previews to a workspace? |
| CMP-011 | Billing & Plans | Does Notion refund the Notion AI add-on if we remove it after one week? |
| CMP-012 | Team Policies | Who approves a request to give an external agency edit access to internal policy pages? |
| CMP-013 | Billing & Plans | What currency are invoices issued in for workspaces billed outside the United States? |
| CMP-014 | Help Center | How do I add a new member to a workspace during the setup wizard? |
| CMP-015 | Team Policies | Is two-factor authentication required for all employees accessing the Team Policies workspace? |
| CMP-016 | Billing & Plans | Which clause covers refunds if we downgrade from Business to Plus mid-year? |
| CMP-017 | Billing & Plans | When we downgrade from Business to Plus what happens to the price difference we already paid? |
| CMP-018 | Billing & Plans | Are seat prices on the Plus plan different for monthly and annual billing? |
| CMP-019 | Help Center | Can members of a teamspace see pages in a private section they were not added to? |
| CMP-020 | Billing & Plans | Does the Business trial start when the workspace is created or when the first member is invited? |
| CMP-021 | Help Center | Does the GitHub integration link pull requests to database items automatically? |
| CMP-022 | Billing & Plans | Do approved nonprofit discounts apply to invoices we already paid before the approval? |
| CMP-023 | Help Center | What template should a new team use first when setting up a project tracker? |
| CMP-024 | Team Policies | How long must we keep audit logs of workspace access under the data retention policy? |
| CMP-025 | Team Policies | Who is allowed to archive a page in the Team Policies workspace once it is published? |

Load the questions from the CSV in this order rather than copying them from
this table; the table is here so the prompt is self-contained.

### Model access
Call models through OpenRouter. Read the key with
`get_openrouter_key()` from `scripts/config.py` (environment variable
`OPENROUTER_API_KEY`). Never print, log, or write the key to a file or trace.
Use a free model and record its exact model ID in the run record.

## Part 2: Phoenix tracing

Add Arize Phoenix tracing so every answer can be followed from question to
retrieved sections to model output.

### Setup
- Add `arize-phoenix` and the OpenInference / OpenTelemetry packages it needs
  to a `requirements.txt` with pinned versions. Check the installed version's
  API rather than assuming one.
- Run Phoenix locally (`phoenix serve`), not a hosted account, so no question,
  section or answer leaves this machine except the model call itself.
- Register a tracer with project name `notion-ai-answer-tracing`, sending to
  the local collector.

### Spans: exactly this shape per question
One trace per question, with one root span and two children:

| Span | OpenInference kind | Must record |
|---|---|---|
| `answer_question` (root) | `CHAIN` | `complaint_id`, `question_text` as input, final answer as output, citation-check result (`pass` / `fail` and reason) |
| `retrieve_sections` (child) | `RETRIEVER` | the query, and for each retrieved section: `document.id` = `section_id`, `document.content` = `section_text`, `document.score`, plus `document.metadata` with `page_id` and `flags` |
| `generate_answer` (child) | `LLM` | exact OpenRouter model ID, the full prompt messages, the raw model output, token counts if returned |

- One model span per question means no automatic retries. If the citation
  check in Part 3 fails, block the answer and record why; do not call the model
  again.
- If you use OpenInference auto-instrumentation for the model call, make sure
  it yields exactly one `LLM` span under `answer_question`, not a duplicate of
  your own.
- Never put the API key, request headers or the environment in any span.

### Print where to look
- At start: the Phoenix UI address (default `http://localhost:6006`) and the
  project name.
- After each question: `complaint_id`, the trace ID (32 hex characters, from the
  root span's context), the citation-check result, and the cited section IDs.
- At the end: the UI address again, with the link to the project's traces.

## Part 3: citation rule (enforced in code, not just in the prompt)

1. **Cite IDs, not clause names.** Citations must use the format `PG-003#1`.
2. **Check citations mechanically.** Every cited ID must be in the set retrieved
   for this question, and every attributed claim must appear word for word in
   that section's text.
3. **Allow "not in the docs" as an answer.** When nothing retrieved supports an
   answer, say the docs don't cover it and point to the nearest real section.
4. **Every answer ends with a fixed source line, `Source: <section_id>`.**
   Multiple IDs are separated by `; `, as in `Source: PG-003#1; PG-099#1`. If no
   section supports the answer, the line is `Source: none`.

How to enforce it:
- Put rules 1–4 in the system prompt, and give the model the retrieved
  sections labelled with their `section_id`.
- After generation, check in code: the last line matches
  `^Source: (none|PG-\d{3}#[1-9]\d*(; PG-\d{3}#[1-9]\d*)*)$`; every cited ID is
  in this question's retrieved set; any text in quotation marks appears
  verbatim in a cited section's `section_text`. Clause-style references such as
  "Section 7.3" with no matching text fail the check.
- An answer that fails is blocked: record it with status `blocked` and the
  reason, and show "Blocked by citation check" instead of the answer.
## Part 4: run record

### Before the first question
Start Phoenix before the first question is asked, and check that its collector
is reachable. If it is not reachable, stop with a clear error and answer
nothing, so no row is written with an empty trace ID. After the last question,
flush the tracer so every span reaches Phoenix before the script exits.

### One row per complaint, in CSV order
Write the 25 rows to one file, `runs/run_record.csv`, for review and for
joining with `output/complaint_trace.csv` on `complaint_id`. Use the `csv`
module with proper quoting, because answers span several lines. Lists are
stored as `; `-separated IDs. Write no other run-record format.

Columns, in this order:

| Column | Content |
|---|---|
| `complaint_id` | from the complaints CSV |
| `question_text` | exactly as given to the agent |
| `answer` | the full model answer including its `Source:` line, or "Blocked by citation check" |
| `status` | `answered`, `not_in_docs` (answer ends `Source: none`) or `blocked` |
| `cited_section_ids` | IDs from the `Source:` line, `; `-separated; empty for `Source: none` |
| `cited_page_ids` | the `page_id` part of each cited ID, same order |
| `retrieved_section_ids` | everything retrieved for this question, best first |
| `citation_check` | `pass` or `fail` |
| `block_reason` | why the check failed; empty on pass |
| `trace_id` | 32-hex trace ID of this question's root span |
| `model_id` | exact OpenRouter model ID used |
| `started_at` | UTC ISO-8601 time the question started |

For a blocked answer, still record the raw model output in the trace, but not
in `answer`.

### Checks to print at the end (PASS/FAIL)
- 25 rows, one per `complaint_id`, in CSV order.
- Every `trace_id` matches `^[0-9a-f]{32}$` and is unique.
- Every `cited_section_ids` entry exists in `output/sections.csv` and is in that
  row's `retrieved_section_ids`.
- `status` agrees with `citation_check` and the `Source:` line.
- No key, header or environment value appears in the run record.
- `python scripts/verify.py` still prints 14/14 PASS.

Do not score answers against `expected_page_id` or the complaint text in this
step; that comparison comes later. Stop after the run, show the check results,
the Phoenix address and three sample rows, and do not commit.
