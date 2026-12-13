## Prompt 1: clean and split


Save the full text of this message to PROMPT.md first, verbatim.

TASK
Clean a messy Notion export and split it into retrieval sections.
Inputs are in data/original/:
- "Notion Workspace Pages Export (messy, 120 pages).csv": 120 rows, columns
  page_id, page_title, workspace, parent_page_id, page_url,
  page_body_markdown, last_edited_at, page_type, word_count, export_warning
- "AI Answer Complaint Questions (25 complaints).csv": 25 rows, 9 columns.
  Do not modify it and do not use it in the cleaning.

RULES
- Never modify anything in data/original/. Before starting, write SHA-256
  hashes of both files to data/original.sha256.
- Scripts go in scripts/, outputs in output/.
- Use one deterministic Python script (scripts/clean_and_split.py) with the
  csv module (read with newline=""; bodies contain multi-line quoted
  fields). No LLM edits. Do not paraphrase, summarise, complete or add words.
- Do not delete pages, pick a "canonical" duplicate, or resolve conflicting
  facts between pages. Report them only.

1. CLEAN each page_body_markdown
- Broken tables (e.g. PG-003, PG-011): if fixing the separator row makes
  header, separator and rows consistent, do that. Otherwise convert each row
  to "Header: value" lines, with unmatched cells as "(unlabelled): value".
  Never drop a cell. Log every table touched.
- Embedded HTML (<div>, <span>, <br>, <details>/<summary>): strip tags, keep
  all text. Keep headings inside or next to HTML (e.g. PG-120, PG-084) as
  headings. Remove <br> from headings.
- Decode &nbsp; and similar entities to normal spaces.
- Collapse consecutive identical headings, and consecutive identical lines or
  sentences (e.g. PG-014, PG-030, PG-065), into one.
- Rejoin sentences split by stray blank lines (e.g. PG-023).
- Heading levels: page title from page_title is the only H1 (drop a body H1
  that repeats it); section headings become H2. A page with no headings
  (e.g. PG-016, 049, 052, 080, 119) is one section whose heading is the page
  title.
- Truncated bodies (export_warning = truncated_body): leave text exactly as
  is, do not finish the sentence, flag "truncated".

2. WORD COUNT
Ignore the word_count column (it is unreliable). Recompute from the cleaned
body: whitespace-separated tokens after removing markdown syntax (#, |, ---,
list markers, bold/italic marks). Count body words only, not the prepended
title and heading.

3. SPLIT into sections
- One section = one heading plus its body (list items and table rows stay
  with it).
- Minimum 20 words, maximum 100 words.
- A section under 20 words merges into the previous section, keeping its
  heading text as a line in the merged body. If it is first on the page,
  merge into the next. If the merge would exceed 100, try the other
  neighbour; if neither fits, keep it alone and flag under_min. A whole page
  under 20 words stays one section, flagged under_min.
- A section over 100 words splits at a paragraph or list-item break; if one
  paragraph alone exceeds 100, split at a sentence boundary. Never split
  mid-sentence or mid-table-row; if a table splits, split between rows and
  repeat the header row.

4. OUTPUTS (all in output/)
a) pages_clean.csv: the original 10 columns plus clean_body_markdown,
   clean_word_count, cleaning_actions, flags.
b) sections.csv and sections.jsonl, one row per section, columns in this
   order, with proper CSV quoting:
   - section_id: "{page_id}#{n}", e.g. PG-001#1, PG-001#2. n counts from 1
     inside each page, in page order, assigned after all merging and
     splitting, no gaps, no repeats, no zero padding. Parts of a split
     section get their own numbers.
   - page_id, page_title, workspace, page_url, last_edited_at
   - heading (for a merged section, the heading it merged into)
   - merged_headings (folded-in headings joined by " | ", else empty)
   - section_text: "{page_title} > {heading}\n{body}" (if heading equals
     page_title, use "{page_title}\n{body}")
   - body_word_count
   - flags (under_min, truncated, split, merged)
c) cleaning_report.md with:
   - count of each defect fixed, and anything not safely fixable
   - groups of identical-title pages and near-duplicate topics, listed with
     page_id, section_ids and last_edited_at, with no decisions made
   - clean_word_count per page and body_word_count per section: min, median,
     max, and how many sections fall outside 20-100 and why
   - median ratio of stated word_count to clean_word_count
   - the full under_min list
d) scripts/verify.py printing PASS/FAIL for:
   - original files' SHA-256 still match data/original.sha256
   - no HTML tags or &nbsp; left in any body or section
   - no consecutive duplicate headings
   - every section is 20-100 body words except those flagged under_min
   - every section_id matches ^PG-\d{3}#[1-9]\d*$ and is unique
   - the part before "#" equals page_id on the same row
   - within each page the numbers are exactly 1..n in file order
   - every page in pages_clean.csv has a #1 section
   - no words lost: after stripping markup, cleaned text equals the original
     except removed duplicates, and every difference is logged

5. HOW TO WORK
Tell me your plan in a few lines, then build, run on all 120 pages, run
verify.py, and show me the report. If the real counts suggest 20-100 is
wrong, tell me; do not change it. Flag ambiguity instead of guessing.
STOP after that. Do not run git init, commit, or create any repo yet
