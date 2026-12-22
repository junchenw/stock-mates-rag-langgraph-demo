# Architecture

How the code in this repository turns a ticker into a sealed, checkable report. This page describes the shipped
code only. Each name in `code font` is a real module, graph node or policy, so you can search for it. How the
project is built with AI assistants is in [AI-assisted development](ai-assisted-development.md). Numbers like #1149 refer to the private tracker; they are not
links.

**V3 changes inputs, not the graph.** The ten nodes and their order are unchanged. Since V2.1, evidence rows keep a
filing's scale word ("millions" and similar) from the statements and, when their own sealed XBRL confirms it, from
notes passages; the MD&A heading parser is a newer version; and a report sealed under an older policy opens
read-only with an "earlier version" note instead of being retired. The safeguard table below was counted at the
V2.1 head and was not recounted for V3; the capability tests V3 relies on are listed in
[EVALUATION.md, section 16.6](EVALUATION.md#166-table-e-capability-checks-offline-tests-that-ship-in-this-repository).

## System context

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/system-architecture-dark.svg">
  <img src="images/system-architecture-light.svg" width="640" alt="System context: the stockmates CLI drives one report engine (a LangGraph graph with hybrid retrieval, code checks and sealed receipts). The engine reads SEC EDGAR and calls the chat and embedding models you choose. Filings, indexes, run checkpoints and receipts live in your artifacts folder; watchlist and company data live in a separate SQLite application database. The Workbench web app and the evaluation tooling are private.">
</picture>

There is no server and no database service. Everything the CLI stores lives in one folder you choose
(`STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT`), plus a local SQLite file for the watchlist and company data. You choose
both models in `.env`, and there is no default or fallback model ([configuration](development/configuration.md)).

## Design choices

The pipeline splits the work by what each side does reliably. These are design choices, stated in the project's
own terms; what each one is measured to contribute is in
[EVALUATION.md, section 15.4](EVALUATION.md#154-what-each-component-contributes).

- **Code does the deterministic work.** SEC acquisition, chunking and both indexes, retrieval and fusion, the
  evidence-pool budget, XBRL figure lines and derived metrics, every citation, number, date, section and
  financial-language check, sealing and offline replay.
- **The model does the judgment.** Choosing what to research, laying out the sections, writing claims from the
  admitted evidence, and one optional synthesis that code checks like any claim.
- **The order is fixed where order matters.** Evidence comes before writing and checks before sealing; no model
  chooses the next node.
- **Verification runs on the finished draft.** Explicit criteria in code, one bounded repair, then refusal. There is
  no separate review stage between nodes.
- **Fixed limits bound every run.** A pool byte budget taken from the writer model's profile, four model stages and
  at most one repair each. No model call in the 12 runs measured in V2.1 Stage 1 (Set U and the regression set,
  [EVALUATION.md, section 15.2](EVALUATION.md#152-stage-1-usage-build-time-and-report-retrieval-zero-cost)) crossed
  the 100,000-token price step; that is observed, not guaranteed.

## The report graph

One report is one run of a fixed [LangGraph](https://github.com/langchain-ai/langgraph) `StateGraph`
(`build_report_graph` in `src/stock_mates/research/report_langgraph.py`). It has ten nodes. Its only branch is the
writer's repair loop (`_after_write`). A second failed check raises an error that ends the run; "run refused" below
marks that exit and is not a node:

```mermaid
flowchart TD
    S([START]) --> prepare
    prepare["prepare<br/>code + embeddings"] --> plan["plan<br/>chat model"]
    plan --> retrieve["retrieve<br/>code + embeddings"]
    retrieve --> build_pool["build_pool<br/>code"]
    build_pool --> prepare_writer["prepare_writer<br/>code"]
    prepare_writer --> plan_sections["plan_sections<br/>chat model"]
    plan_sections --> write["write<br/>chat model"]
    write -- "a check failed, first time" --> write
    write -- "checks pass" --> compose["compose<br/>code"]
    write -. "failed after one repair" .-> X([run refused, nothing shown])
    compose --> analyze["analyze<br/>chat model"]
    analyze --> publish["publish<br/>code"]
    publish --> E([END])
    classDef model fill:#fff1e5,stroke:#bc4c00,color:#1f2328
    classDef code fill:#ddf4ff,stroke:#0969da,color:#1f2328
    classDef stop fill:#fff8c5,stroke:#9a6700,color:#1f2328
    class plan,plan_sections,write,analyze model
    class prepare,retrieve,build_pool,prepare_writer,compose,publish code
    class X stop
```

| Node | Kind | What it does |
|---|---|---|
| `prepare` | code (+ embeddings) | Downloads the latest 10-K and the 10-Qs filed since into an immutable corpus. Splits them into structured chunks and builds the keyword index and the vector index for that scope. |
| `plan` | **chat model** | The planner's research stage reads the company context (excerpts and headings from the issuer's own filings, marked as context, never evidence) and a compact inventory of the filings, before any retrieval, and picks the questions, text needs and figure needs the report should cover. |
| `retrieve` | code + embeddings | Ranks chunks for each need with BM25 over SQLite FTS5 (with query variants) and cosine similarity in LanceDB. The two lists are fused by equal-weight reciprocal rank fusion (k = 60). |
| `build_pool` | code | Admits the passages the writer may see (`P1`, `P2`, …) within a byte limit taken from the writer model's profile, under fixed freshness and notes-scope rules. |
| `prepare_writer` | code | Builds the figure lines from the filings' XBRL facts: key metrics, segment and per-share lines, and derived metrics computed in code. Only the derived lines go into the writer's normal request, as `F#` rows; code prints the rest into the report. |
| `plan_sections` | **chat model** | The planner's structure stage lays out 3 to 8 sections over the admitted passages, the same `P#` rows the writer reads (it does not see the `F#` lines). |
| `write` | **chat model** | The writer drafts every section as claims. Each claim cites `P#` or `F#` rows. Code checks the draft, and a failing draft gets at most one repair call. |
| `compose` | code | Builds the report record and seals it into a receipt. |
| `analyze` | **chat model** | One extra writer call, which receives all of the report's figure lines, adds at most one short, hedged synthesis per section, connecting two or more facts the report already establishes. Code checks each item as it checks claims and drops any that fails; a failed or skipped call leaves the factual report unchanged. A failed, skipped or invalid analysis reply never refuses the report: without it the report is saved with no analysis paragraphs, and only the receipt records that (a known limit: no reader note says so). |
| `publish` | code | Replays the receipt in full and saves it atomically beside its sources. |

**Model calls per report.** A normal run makes four chat calls: the planner's research stage, its structure
stage, the writer, and the analysis call. Each planner stage may make one repair call, which lists the failed checks, if its validator rejects the reply. The writer
may make one repair call if a check rejects its draft (`MAX_WRITER_ATTEMPTS = 2`). Embeddings are used for the
passages at indexing time and for the queries at retrieval time. Everything else is deterministic code. No model
chooses the next node.

**Checkpoints.** After every node, the run state is saved to its own SQLite checkpoint (LangGraph's
`SqliteSaver`). `stockmates continue` resumes an interrupted run from that checkpoint. Paid stages may only reuse
the results the checkpoint references, and the checkpoint alone chooses the next node.

## One report, end to end

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/architecture-e2e-dark.svg">
  <img src="images/architecture-e2e-light.svg" width="480" alt="Stock Mates end to end. SEC EDGAR filings and XBRL facts enter a fixed LangGraph graph of ten nodes: prepare (code and embeddings: chunk, SQLite FTS5 and LanceDB), plan (model: pick the questions and needs), retrieve (code and embeddings: BM25 and vectors fused by RRF), build_pool (code: admit passages P# to a byte budget), prepare_writer (code: XBRL figure lines F#), plan_sections (model: 3 to 8 sections), write (model: claims citing P# and F#; code checks every claim, withholds a sentence that breaks a numeric rule, one repair), compose (code: build and seal the receipt), analyze (model: optional synthesis, checked; a failed, skipped or invalid reply never refuses the report, which is saved without it) and publish (code: replay, save atomically). Every node is checkpointed to SQLite. The sealed receipt and its sources are opened with checks, replayed offline and asked about, and the indexes are searched. A check that fails after the repair refuses the run and nothing is shown.">
</picture>

The same run as a sequence:

```mermaid
sequenceDiagram
    autonumber
    participant CLI as stockmates report
    participant G as Report graph
    participant SEC as SEC EDGAR
    participant M as Chat model
    participant E as Embedding model
    participant A as Artifacts folder
    CLI->>G: ticker
    G->>SEC: filings and XBRL facts
    G->>E: embed chunks
    G->>A: corpus, FTS5 index, vectors
    G->>M: planner, research stage (filing inventory)
    M-->>G: questions and needs
    G->>E: embed queries
    Note over G: BM25 + vectors, RRF fusion, admit P# rows, print F# lines
    G->>M: planner, structure stage (admitted rows)
    M-->>G: 3 to 8 sections
    G->>M: writer (sections, P# rows, derived F# rows)
    M-->>G: claims with citations
    Note over G: code checks, at most one repair
    G->>A: sealed receipt and sources
    CLI->>A: stockmates open: seal, schema and citation checks
```

## Evidence, citations and checks

In its normal request, the writer sees two kinds of evidence and nothing else:

- **Passages (`P#`)**: filing text admitted to the pool. A passage is stored with its source position.
- **Derived figure lines (`F#`)**: metrics code computes from sealed XBRL observations, with their period and unit.
  The model never supplies a figure from memory.

The other figure lines (key metrics, segment and per-share lines) are printed into the report by code and are not in
the writer's normal request; a repair request can add their values. So a claim can cite an older passage while a newer
value appears only among the printed figure lines. That issue is still open (#1442).

```mermaid
flowchart TD
    D[Writer draft] --> C1{Every claim cites<br/>admitted rows?}
    C1 -- yes --> C2{Every number<br/>verbatim in its citation?}
    C2 -- yes --> C3{Dates and periods<br/>grounded?}
    C3 -- yes --> C4{No trade or<br/>recommendation language?}
    C4 -- yes --> C5{Sections from<br/>the plan only?}
    C5 -- yes --> OK[compose and seal]
    C1 -- no --> R{First failure?}
    C2 -- no --> R
    C3 -- no --> R
    C4 -- no --> R
    C5 -- no --> R
    R -- yes --> FIX[one repair call<br/>a numeric patch or a fresh draft] --> D
    R -- no --> X[run refused,<br/>nothing shown]
```

- **Citations.** A claim must cite admitted rows, and its section must be one of the structure plan's section IDs
  (`report-writer-specifics.v17`).
- **Numbers** (`numeric-claim-policy.v11`, `src/stock_mates/research/report_claim_checks.py`). Apart from dates, years
  and filing references, every number written in digits in a claim must appear in its own cited text, and a percentage,
  percentage-point or basis-point figure must appear there with the same unit. The writer is told to copy an amount's
  currency, scale word and sign too, but this check does not refuse a wrong currency, scale word or sign when the
  digits match (for scale words, see
  [EVALUATION section 16.10](EVALUATION.md#1610-after-the-refresh-two-findings-three-fixes-and-a-post-fix-check), K2).
  A number with an up or down word fails when every matching cited occurrence says the opposite. This is a tripwire,
  not proof: a verbatim number on the wrong metric or period still passes, which is why faithfulness is measured
  separately ([EVALUATION.md](EVALUATION.md)).
- **Withholding** (`writer-claim-withholding.v6`, `src/stock_mates/research/report_planner_led_writer.py`). A claim
  that fails a numeric rule is shortened to the sentences that pass, or withheld whole, within a cap that scales with
  the number of items; a draft over the cap goes to the one repair. The evidence view counts withheld claims ("N
  claim(s) withheld by numeric policy"); the readable view does not. Rule N7 always withholds a sentence that copies a
  bare amount from a notes table whose caption sets its scale: nothing is converted, the item is outside the cap and
  the repair, and a first draft whose only findings are N7 is accepted with no repair call. Withholding drops the
  whole sentence, including any correct value in it.
- **Dates and periods.** Full dates in a claim must be grounded in the cited rows
  (`src/stock_mates/research/report_claim_dates.py`).
- **Financial language.** Trade instructions, buy, sell or hold recommendations and secret-like strings are
  refused. Every report carries a fixed not-financial-advice notice.
- **Fail closed.** A check that fails after the one repair refuses the run. A refused run shows no partial report.

## The receipt

```mermaid
flowchart LR
    RUN[compose] --> SEAL["receipt<br/>report, plan, evidence, policies, usage<br/>sealed by SHA-256"]
    SEAL --> SRC["sources/&lt;sha256&gt;.json<br/>each retained source, stored once"]
    SEAL --> OPEN["stockmates open<br/>schema, seal, sources and citations<br/>no replay, no model call"]
    SEAL --> VER["stockmates verify-receipt<br/>full deterministic replay, offline"]
```

- **Opening** a saved report checks its schema and seal, that every source object exists, and that every passage
  citation resolves in the receipt's own `sources/` and every figure citation resolves to its sealed observation.
  Any failure refuses (#1390).
- **Replaying** (`stockmates verify-receipt`, and at save time) rebuilds the deterministic parts from the retained
  sources, offline, with no model call.
- **Policy versions.** Each receipt records the policy versions it was made under. A receipt made under an older
  policy still opens, read-only, with an "earlier version" note that names each difference. Full replay needs the code that
  wrote the receipt: newer code declines to replay it and names the policy versions that differ.
- **What a seal proves.** Digests prove integrity: the report and its sources are unchanged since they were saved.
  They do not prove that the filings are authentic or that a claim's meaning is right. Replay proves integrity, not
  meaning.

## Crash and continue

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/crash-continue-dark.svg">
  <img src="images/crash-continue-light.svg" width="400" alt="Crash and continue. stockmates report runs the graph, checkpoints every node to SQLite and retains each paid result. If the process dies between nodes, stockmates continue in a fresh process takes the lock, reconciles the dead run, reopens the pinned evidence with no new download, reuses the paid results with no model call and runs only the unfinished nodes, giving the same sealed receipt. A run that died inside a paid call is indeterminate and continue refuses it, so no call is resent. Shown by 18 offline tests in tests/test_report_langgraph_recovery.py; the pinned evidence by tests/test_report_preparation.py.">
</picture>

- **A checkpoint after every node.** LangGraph's SQLite saver writes each run's state to its own file before the
  next node starts. The state is small and plain: 77,824 bytes in the recovery test, with no filing text, and it
  is decoded strictly (plain msgpack only, never pickle).
- **Continue in a fresh process.** `stockmates continue <run-id>` takes the one-backend lock, reconciles a run
  whose process died, and reopens the evidence the run pinned when it was prepared: for a run that died after
  preparation, no new filing download and no re-embedding. Each paid stage reuses its retained result only when the recorded request matches the one
  recomputed now; then only the unfinished nodes run.
- **No call sent twice.** A process that dies inside a model call leaves the run *indeterminate*, and continue
  refuses it, because that call may have been billed. Every other refusal (changed evidence, configuration or
  retained result, a second backend) comes before any provider call and leaves the run continuable.
- **The same report.** A continued run seals the same receipt, digest for digest, as an uninterrupted one. A saved
  report opens on its seal, schema and citation checks: on a development receipt the open path takes about 0.75 s
  in a fresh Python process after interpreter start-up, 0.22 s of it opening, checking and rendering. `stockmates verify-receipt` replays the
  deterministic stages offline.

See it yourself, with no key or network (18 tests, about 9 s, crash in one process and continue in another; the
pinned-evidence cases are in `tests/test_report_preparation.py`):

```sh
uv run python -m pytest tests/test_report_langgraph_recovery.py -q
```

These are tests with fake model providers, not a measurement on a paid V2 run. The one paid check is historical: on
an earlier pipeline (2026-11-07) a server was killed after the planner and embedding calls, and continue finished
the report with no planner, embedding or preparation call repeated.

## Views

`stockmates open` renders a receipt without calling a model:

- the **readable view** (default): business snapshot, up to 12 key figures chosen by a fixed rule, the sections,
  coverage, sources grouped by filing, and the main limitations (`src/stock_mates/workbench/cli/readable.py`);
- the **evidence view** (`--evidence`): every claim, figure observation, source excerpt, coverage row and limitation
  (`src/stock_mates/workbench/cli/render.py`);
- `--format markdown|pdf --out <file>` saves either view to a file, and `--format json` prints the report as JSON. PDF needs the `pdf` extra
  (`src/stock_mates/workbench/cli/export.py`).

## Safeguards

| Risk | Safeguard |
|---|---|
| Invented facts or figures | The writer's evidence is only admitted rows and code-computed figure lines; a repair request can also carry text from its own draft and the values of other figures. Figures come from XBRL in code. Every claim must cite, and numbers must be verbatim in the citation. |
| A report that quietly degrades | Checks fail closed. One repair, then refusal. No fallback model or provider. |
| Prompt injection from filing text | The prompts mark filing text as untrusted data, never instructions. Output is accepted only through the schema and the code checks, and the model never chooses the next step. |
| Investment advice | No trade, order or portfolio features. Recommendation language is refused, and a fixed notice is added. |
| Tampered or stale saved reports | Sealed receipts. Opening checks the seal and the citations. Older policies are labelled. |
| Leaked keys | Keys only in `.env` or the environment. `init` never writes one, `doctor` never prints one, and `doctor` checks that `.env` is git-ignored. |
| Paths outside the artifacts folder | The folder must be absolute and outside the repository. Links, junctions and OneDrive placeholders are refused. |
| Flaky or networked tests | The test suite is offline: sockets are disabled, and models, time and randomness are mocked. |

### Kept and tested at the V2.1 head

Each safeguard below is kept and tested at the V2.1 head: a named offline test exercises its refusal or its
behaviour. This shows the code as it is now, not that nothing was lost on the way there. The one exception is
filing text as untrusted data, which is instructed in the prompts and not tested.

| Safeguard | Enforced in | A test that exercises it |
|---|---|---|
| Every claim cites an admitted `P#` or `F#` | `src/stock_mates/research/report_planner_led_writer.py`, `src/stock_mates/research/report_pool_direct_writer.py` | `tests/test_report_writer_completeness.py` (unknown citation refused) |
| Numbers verbatim in the cited text | `src/stock_mates/research/report_claim_checks.py` | `tests/test_report_writer_completeness.py::test_numeric_policy_conflict_wrong_passage_figure_repaired_or_withheld` |
| Dates and periods grounded | `src/stock_mates/research/report_claim_dates.py` | `tests/test_report_claim_dates.py::test_claim_dates_fail_only_on_an_invented_day` |
| A claim's section is a planned section | `src/stock_mates/research/report_pool_direct_writer.py` | `tests/test_report_section_plan.py::test_section_writer_rejects_bad_ids_and_resolutions` |
| Recommendation and advice language refused | `src/stock_mates/research/report_claim_checks.py` | `tests/test_report_writer_safety_boundary.py` |
| One writer repair, then refusal | `src/stock_mates/research/report_langgraph.py` | `tests/test_report_langgraph.py::test_graph_repairs_a_validation_failure_at_most_once` |
| Planner validators, one repair | `src/stock_mates/research/report_planner.py` | `tests/test_report_planner.py::test_a_second_invalid_reply_fails_the_report_closed_after_exactly_one_repair` |
| Opening checks seal, schema and citations | `src/stock_mates/research/report_planner_led_receipt.py` | `tests/test_report_receipt_open.py::test_a_passage_citation_naming_another_accession_refuses` |
| Full offline replay | `src/stock_mates/research/report_planner_led_receipt.py` | `tests/test_report_receipt_open.py::test_verify_receipt_refuses_retired_formats_and_broken_seals` |
| No default model, no silent fallback | `src/stock_mates/config.py`, `src/stock_mates/llm/model_profiles.py` | `tests/test_model_selection.py::test_unset_and_blank_models_refuse_with_the_generated_menus` |
| Continue refuses an indeterminate run; no paid call resent | `src/stock_mates/research/report_runs.py`, `src/stock_mates/research/report_langgraph.py` | `tests/test_report_langgraph_recovery.py::test_a_failed_analysis_call_is_never_resent_on_continue` |
| Pool byte budget from the writer model's profile | `src/stock_mates/llm/model_profiles.py`, `src/stock_mates/research/report_pool_direct_writer.py` | `tests/test_report_profile_derived_limits.py::test_the_pool_limit_is_the_budget_or_the_request_room` |
| Offline tests: sockets disabled | `tests/_offline_network_guard.py` | `tests/test_offline_network.py::test_python_socket_creation_is_blocked` |
| Older-policy receipts open read-only with a note | `src/stock_mates/research/report_planner_led_receipt.py` | `tests/test_cli_readable.py::test_an_older_policy_report_keeps_its_note_in_the_readable_view` |
| Filing text treated as untrusted data | prompt text in `src/stock_mates/research/report_planner.py` and `src/stock_mates/research/report_pool_direct_writer.py` | none: instructed, not tested |

So 14 of 15 safeguards have a test that exercises them. The structural defences against injected instructions are
the rows above it: the schema, the code checks and the fixed graph.

## Questions: `retrieve` and `ask`

Two commands work on one question at a time, outside the report graph. They are different things, and neither
changes a saved report.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/retrieval-paths-dark.svg">
  <img src="images/retrieval-paths-light.svg" width="400" alt="Two retrieval paths over the same prepared filings (chunks in SQLite FTS5 and LanceDB). stockmates retrieve: one BM25 query over every substantive question word, one query embedding, reciprocal rank fusion with k = 60, top 10 with each arm's rank, no chat-model call. The report graph's retrieve node: the planner's 6 to 13 topics, the original keyword query variants, dense ranking per topic, the same fusion, top 10 per topic, then the evidence pool and the writer. The fixed keyword arm put 50 rather than 52 of 87 key items in the pool on broad report topics, so it was not adopted there. stockmates ask answers from a saved report's evidence in one chat-model call.">
</picture>


```mermaid
flowchart LR
    Q1["stockmates retrieve TICKER question"] --> S["the company's report scope<br/>(filings an earlier report prepared)"]
    S --> K["keywords: one BM25 query over<br/>every substantive question word"]
    S --> D["meaning: one embedded query<br/>(configured embedding model),<br/>cosine in LanceDB"]
    K --> F["RRF, k = 60, top 10"]
    D --> F
    F --> P["passages with keyword,<br/>meaning and fused ranks<br/>no chat-model call"]
    Q2["stockmates ask REPORT question"] --> R["the saved report's own evidence<br/>(no new search)"]
    R --> M["one chat-model call"]
    M --> C["answer whose citations resolve<br/>to the report's sources"]
```

- **`stockmates retrieve`** (`src/stock_mates/research/question_retrieval.py`) searches the filings a previous
  `stockmates report` prepared for that company. It makes no chat-model call, but it embeds the question once with
  the embedding model you configured, which is billed if that is a paid provider (a local model costs nothing). It saves nothing, and prints the top passages with all three ranks. `--json` adds every ranking in full, including
  the report path's original keyword and fused rankings as a baseline.
- **`stockmates ask`** (`src/stock_mates/workbench/modules/report_qa/service.py`) answers one question from the
  evidence a saved report already holds, in one model call, with no conversation history. Each citation must
  resolve to the report's own sources, and the answer carries the same not-financial-advice notice.
- **Two keyword arms.** Question retrieval uses one any-term BM25 query; the report graph's `retrieve` node keeps
  the original query variants. On specific questions the new arm ranks the right passage higher; on a report's
  broad planner topics it lost evidence, so reports were not changed
  ([EVALUATION.md, section 14](EVALUATION.md#14-v2-rag-evaluation-retrieval-first-1501)).

Question retrieval on the V2 question sets, scored against dense alone and the original hybrid. The current V3 result, on
a different question set, is in [EVALUATION.md, section 16.4](EVALUATION.md#164-v3-benchmark-question-retrieval-demonstrated-capability-diagnostic):

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/v2-retrieval-dark.svg">
  <img src="images/v2-retrieval-light.svg" width="400" alt="Question retrieval, MRR@10 and recall@10. Development, 55 questions: keyword arm original 0.12 and 14; fixed 0.48 and 42; dense alone 0.54 and 45; hybrid with the original arm 0.44 and 43; shipped hybrid 0.58 and 45. Held-out, 8 questions: original keyword arm 0.167 and 2; fixed 0.450 and 6; dense alone 0.516 and 6; hybrid with the original arm 0.385 and 5; shipped hybrid 0.625 and 5.">
</picture>

## Where the code lives

| Part | Modules |
|---|---|
| CLI | `src/stock_mates/workbench/cli/` |
| Graph and run admission | `src/stock_mates/research/report_langgraph.py`, `src/stock_mates/research/report_admission.py`, `src/stock_mates/research/report_runs.py` |
| Stage implementations | `src/stock_mates/research/report_planner_led_runtime.py` |
| SEC acquisition and indexing | `src/stock_mates/research/report_preparation.py`, `src/stock_mates/sec_exact_acquisition.py`, `src/stock_mates/retrieval/sec_structural_extraction.py` |
| Planner (both stages) | `src/stock_mates/research/report_planner.py`, `src/stock_mates/research/report_filing_inventory.py` |
| Retrieval | `src/stock_mates/research/report_planner_led.py`, `src/stock_mates/retrieval/hybrid_fusion.py`, `src/stock_mates/retrieval/lancedb_index.py` |
| Evidence pool | `src/stock_mates/research/report_planner_led.py`, `src/stock_mates/research/report_pool_freshness.py`, `src/stock_mates/research/report_notes_scope.py` |
| Figure lines | `src/stock_mates/research/report_key_metrics.py`, `src/stock_mates/research/report_segment_lines.py`, `src/stock_mates/research/report_derived_metrics.py` |
| Writer and checks | `src/stock_mates/research/report_pool_direct_writer.py`, `src/stock_mates/research/report_claim_checks.py`, `src/stock_mates/research/report_claim_dates.py` |
| Receipt | `src/stock_mates/research/report_planner_led_receipt.py`, `src/stock_mates/retrieval/artifact_publication.py` |
| Questions | `src/stock_mates/research/question_retrieval.py`, `src/stock_mates/workbench/modules/report_qa/service.py` |
| Models and settings | `src/stock_mates/llm/model_profiles.json`, `src/stock_mates/llm/chat_providers.py`, `src/stock_mates/llm/embeddings.py`, `src/stock_mates/config.py` |

The Python package is named `stock_mates.workbench.cli` for historical reasons. The Workbench web app, its HTTP
layer and the evaluation tooling are private layers over the same engine; the engine never imports them, and they
are not in this copy.

---

Copyright 2026 Junchen Wang. Licensed under the [Apache License 2.0](../LICENSE); see [NOTICE](../NOTICE).
