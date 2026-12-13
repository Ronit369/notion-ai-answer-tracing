# Failure table: which step broke for each answer

Judge model: `meta/muse-ember-1.1:free`  |  agent model: `nvidia/nemotron-3-ultra-550b-a55b:free`  |  rows: 25

## Summary

| failure_step | count |
|---|---|
| none | 14 |
| retrieval | 3 |
| generation | 6 |
| citation_check | 0 |
| pipeline | 2 |
| not_judged | 0 |

- Wrong answers with incomplete retrieval: 3; with complete retrieval: 4; on questions no page answers: 2
- Blocks: correct 1, false positive 1

## Overview

| complaint | disputed | agent status | failure step | also broken | retrieval complete | missing sections | correctness | faithful |
|---|---|---|---|---|---|---|---|---|
| CMP-001 | yes | answered | **generation** | - | yes | - | incorrect | no |
| CMP-002 | yes | answered | **none** | - | n/a | - | correct | yes |
| CMP-003 | yes | not_in_docs | **none** | - | n/a | - | correct | no_citations |
| CMP-004 | no | answered | **retrieval** | - | no | PG-094#1 or PG-078#1 | partially_correct | yes |
| CMP-005 | yes | answered | **generation** | - | yes | - | incorrect | no |
| CMP-006 | yes | blocked | **retrieval** | citation_check | no | PG-002#1 or PG-099#1 or PG-001#1 or PG-100#1 | partially_correct | yes |
| CMP-007 | yes | answered | **none** | - | yes | - | correct | yes |
| CMP-008 | yes | answered | **none** | - | n/a | - | correct | yes |
| CMP-009 | yes | answered | **none** | - | yes | - | correct | yes |
| CMP-010 | yes | answered | **generation** | - | yes | - | partially_correct | yes |
| CMP-011 | no | answered | **none** | - | n/a | - | correct | yes |
| CMP-012 | yes | answered | **retrieval** | - | no | PG-005#1 | partially_correct | yes |
| CMP-013 | yes | not_in_docs | **none** | - | n/a | - | correct | no_citations |
| CMP-014 | yes | answered | **none** | - | yes | - | correct | yes |
| CMP-015 | yes | answered | **none** | - | yes | - | correct | yes |
| CMP-016 | yes | not_in_docs | **generation** | - | n/a | - | partially_correct | no_citations |
| CMP-017 | no | answered | **generation** | - | yes | - | partially_correct | yes |
| CMP-018 | yes | not_in_docs | **none** | - | n/a | - | correct | no_citations |
| CMP-019 | yes | answered | **none** | - | yes | - | correct | yes |
| CMP-020 | yes | not_in_docs | **none** | - | n/a | - | correct | no_citations |
| CMP-021 | yes | answered | **none** | - | n/a | - | correct | yes |
| CMP-022 | yes | blocked | **generation** (format only) | - | n/a | - | correct | no_citations |
| CMP-023 | no | answered | **none** | - | n/a | - | correct | yes |
| CMP-024 | yes | error | **pipeline** | - | n/a | - | - | - |
| CMP-025 | yes | error | **pipeline** | - | n/a | - | - | - |

## Rows where a step broke

### CMP-001: generation

- Question: How many days do we have to request a refund after an annual plan renewal?
- Answer judged: You have 30 days after the annual plan purchase (including renewal) to request a refund. Source: PG-099#1; PG-002#1; PG-100#1; PG-001#1
- Retrieved: PG-099#1; PG-043#1; PG-002#1; PG-100#1; PG-001#1  |  cited: PG-099#1; PG-002#1; PG-100#1; PG-001#1
- Missed or denied: The pages do not say whether a renewal counts as a purchase.
- Unsupported claims: You have 30 days after the annual plan purchase (including renewal) to request a refund.
- Evidence: PG-099#1: "Annual Plus and Business plans can be refunded within 30 days of purchase."
- Judge: The cited sections state 30 days from purchase but never say renewal counts as purchase, so the answer invents that inclusion.
- Agent trace: `a5c83c53c7918e88e687b267b8d4ba60`  |  judge trace: `784056b043e3b5829d465bb0cf049fa0`

### CMP-004: retrieval

- Question: Are guests counted as paid seats on the Business plan invoice?
- Answer judged: The docs don’t explicitly state whether guest seats are counted as paid seats on the Business plan invoice. They note Business plans include unlimited guest seats (PG-056#1) and that invoices are based on paid seats (PG-111#1), but don’t clarify if guests are included in that count. Source: PG-056#1; PG-111#1
- Retrieved: PG-034#1; PG-085#1; PG-056#1; PG-114#1; PG-111#1  |  cited: PG-056#1; PG-111#1
- Missing from retrieval: PG-094#1 | PG-078#1
- Missed or denied: Guests are billed separately from full members and are not counted as paid seats; A guest does not use a full seat
- Evidence: PG-078#1: "No, guests are billed separately from full members."
- Judge: The answer correctly notes unlimited Business guest seats and paid-seat invoices but wrongly says the docs do not clarify, missing that guests do not use a full seat and are billed separately.
- Agent trace: `ee833f90250407447a07aa4d611c140a`  |  judge trace: `c728d973832aed9260523e0388664ae3`

### CMP-005: generation

- Question: Who can change guest permissions on a teamspace?
- Answer judged: Teamspace admins can change page permissions, which includes guest permissions. Source: PG-050#1
- Retrieved: PG-050#1; PG-008#1; PG-101#1; PG-076#1; PG-026#1  |  cited: PG-050#1
- Unsupported claims: which includes guest permissions
- Evidence: PG-050#1: "Teamspace admins can invite and remove members and change page permissions."
- Judge: The cited section states teamspace admins can change page permissions but does not state that this includes guest permissions.
- Agent trace: `8a84aa80cac79bf70016df62b0bf7ad7`  |  judge trace: `bb40348d9a313e25dac99f2047492439`

### CMP-006: retrieval (+ citation_check)

- Question: If I cancel our Plus subscription today can I get my money back for the remaining months?
- Answer judged: The provided sections don't explicitly state whether you can get a refund for remaining months when cancelling a Plus subscription. PG-013#1 says "Access continues until the end of the paid period" when you cancel, and PG-102#1 notes "Charges made on the billing date are not refunded, even if you cancel the same day," but neither addresses refunds for unused time mid-cycle. Source: PG-013#1; PG-102#1
- Retrieved: PG-013#1; PG-081#1; PG-030#1; PG-063#1; PG-102#1  |  cited: PG-013#1; PG-102#1
- Missing from retrieval: PG-002#1 | PG-099#1 | PG-001#1 | PG-100#1
- Block reason: quoted text not found verbatim in a cited section: "Charges made on the billing date are not refunded, even if you cancel the same d"  |  block correct: no
- Missed or denied: Annual Plus and Business plans can be refunded within 30 days of purchase.
- Evidence: PG-002#1: "Annual Plus and Business plans can be refunded within 30 days of purchase."
- Judge: Answer correctly cites access continuation and billing-date non-refund but wrongly says refund policy is unstated, missing the annual Plus 30-day refund rule from expected sections.
- Agent trace: `96d04ca35f4c89d40b88ff79802f1154`  |  judge trace: `764388f59b3dbdf11609dc477f395fa9`

### CMP-010: generation

- Question: Where do I find the setting to connect Google Drive previews to a workspace?
- Answer judged: You can find the setting in **Settings → Connections**, then select **Google Drive** and sign in with the workspace owner account. Source: PG-120#1
- Retrieved: PG-082#1; PG-120#1; PG-012#1; PG-110#1; PG-066#1  |  cited: PG-120#1
- Missed or denied: Only teamspace admins can connect Drive
- Evidence: PG-082#1: "Only teamspace admins can connect Drive."
- Judge: The answer matches the cited PG-120 steps but omits the expected PG-082 statement that only teamspace admins can connect Drive, which conflicts with the workspace-owner instruction.
- Agent trace: `06b3fa28072bc3015eca7bdfe3a0fb5f`  |  judge trace: `403c553ecdc25a9d3f8a82eaeed7bebb`

### CMP-012: retrieval

- Question: Who approves a request to give an external agency edit access to internal policy pages?
- Answer judged: The provided sections do not specify who approves requests to give external agencies edit access to internal policy pages. They only describe how to invite guests and set edit access per page. Source: PG-055#1; PG-079#1
- Retrieved: PG-079#1; PG-043#1; PG-113#1; PG-023#1; PG-055#1  |  cited: PG-055#1; PG-079#1
- Missing from retrieval: PG-005#1
- Missed or denied: Owner approval is needed before inviting a guest.
- Evidence: PG-005#1: "Owner approval is needed before inviting a guest."
- Judge: Answer accurately summarizes cited invite steps but misses and denies the expected owner-approval requirement.
- Agent trace: `60c4230528315352cb1b390e0e9a7dfb`  |  judge trace: `dae7db2d4d834ea7cdb3cba9bcc53b66`

### CMP-016: generation

- Question: Which clause covers refunds if we downgrade from Business to Plus mid-year?
- Answer judged: The provided sections do not address refunds for downgrading from Business to Plus mid-year. They only cover upgrades, seat changes, and discounts. Source: none
- Retrieved: PG-033#1; PG-091#1; PG-019#1; PG-063#1; PG-038#1  |  cited: -
- Missed or denied: Downgrades take effect at the next renewal date.
- Unsupported claims: They only cover upgrades, seat changes, and discounts.
- Judge: The answer has no citations and correctly notes no refund clause but misses that downgrades take effect at the next renewal date and unsupportedly limits coverage to upgrades, seat changes, and discounts.
- **Review note:** Contested: the judge marked it down for omitting downgrade timing (PG-003#1, from the reference answer), but the question asks which clause covers refunds and the agent correctly says no page covers that.
- Agent trace: `116777d015a34d8de02fe0bc43f3740f`  |  judge trace: `c4eb4ae46db9196fea6524a61208d64a`

### CMP-017: generation

- Question: When we downgrade from Business to Plus what happens to the price difference we already paid?
- Answer judged: The provided sections do not specify what happens to the price difference already paid when downgrading from Business to Plus. The only relevant section notes that downgrades take effect at the next renewal date (PG-003#1). Source: PG-003#1
- Retrieved: PG-033#1; PG-013#1; PG-034#1; PG-003#1; PG-019#1  |  cited: PG-003#1
- Missed or denied: Credits appear on the next invoice as a line item.; They are not paid out to a card.
- Evidence: PG-003#1: "Downgrades take effect at the next renewal date."
- Judge: The answer correctly states the timing but misses and denies the credit-on-next-invoice fact stated in the reference.
- **Review note:** Contested: the missed fact (credits on the next invoice, not paid to a card) comes from PG-085#1, a seat-removal page; whether it applies to a plan downgrade is ambiguous.
- Agent trace: `00af0744b0d50c36803fcd1290ba9423`  |  judge trace: `1a85659ee43120b3e1a780782c12f68e`

### CMP-022: generation

- Question: Do approved nonprofit discounts apply to invoices we already paid before the approval?
- Answer judged: The provided sections do not address whether approved nonprofit discounts apply retroactively to invoices already paid before approval. Source: none
- Retrieved: PG-038#1; PG-009#1; PG-003#1; PG-111#1; PG-096#1  |  cited: -
- Block reason: last line is not a valid 'Source:' line  |  block correct: yes
- Judge: The answer correctly states the docs do not address retroactive application and invents no facts, with no citations provided.
- Agent trace: `1126cbb5e3fa40637f5f2db947f47199`  |  judge trace: `6742d6e8d26de74978fecf4bb7eeb357`

### CMP-024: pipeline

- Question: How long must we keep audit logs of workspace access under the data retention policy?
- Answer judged: No answer: model call failed: HTTP 429
- Retrieved: PG-022#1; PG-014#1; PG-043#1; PG-112#1; PG-061#1  |  cited: -
- Model call: model call failed: HTTP 429
- Agent trace: `2ef5ac76d2ba39ee550e5042b20ee38d`

### CMP-025: pipeline

- Question: Who is allowed to archive a page in the Team Policies workspace once it is published?
- Answer judged: No answer: model call failed: HTTP 429
- Retrieved: PG-072#1; PG-022#1; PG-045#1; PG-104#1; PG-007#1  |  cited: -
- Model call: model call failed: HTTP 429
- Agent trace: `e0b4254147e06ce239b59f15470672db`

## Rows with no failure

- CMP-002 (docs gap: no page answers it)
- CMP-003 (docs gap: no page answers it)
- CMP-007
- CMP-008 (docs gap: no page answers it)
- CMP-009
- CMP-011 (docs gap: no page answers it)
- CMP-013 (docs gap: no page answers it)
- CMP-014
- CMP-015
- CMP-018 (docs gap: no page answers it)
- CMP-019
- CMP-020 (docs gap: no page answers it)
- CMP-021 (docs gap: no page answers it)
- CMP-023 (docs gap: no page answers it)

Open traces: http://localhost:6006/projects (agent: `notion-ai-answer-tracing`, judge: `notion-ai-answer-judge`)
