# Stock Mates — Evidence-grounded financial research with RAG & LangGraph

[![CI](https://github.com/junchenw/stock-mates-rag-langgraph-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/junchenw/stock-mates-rag-langgraph-demo/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)

[Sample report](#sample-report) · [Quickstart](#quickstart) · [Architecture](#how-stock-mates-works) ·
[Evaluation](#evaluation-results) · [Model comparison](#comparison-with-general-purpose-ai-models) ·
[Documentation](#technical-documentation)

## Overview

Stock Mates is an AI-powered financial research pipeline that generates company research reports from SEC filings,
with an emphasis on factual accuracy, evidence traceability and reproducibility.

It combines hybrid retrieval (BM25 and vector search), structured financial data (XBRL) and deterministic
calculations within a [LangGraph](https://github.com/langchain-ai/langgraph) workflow. Language models plan the
research and write the report, while code validates numerical evidence, checks citation references and enforces
quality rules.

Each report includes a verifiable evidence trail and a receipt that supports offline replay.

**Try it:** the [Quickstart](#quickstart) needs no API key and makes no model call.

**Repository scope:** This repository contains the command-line application and its tests. The Workbench web
application, evaluation tooling and answer keys are excluded.


## How Stock Mates works

Stock Mates plans in two stages. Before retrieval, an LLM reads company information to decide what to research. After
retrieval, a second LLM stage organises the report around the evidence found, and the writer draws on the same
evidence pool.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.svg">
  <img src="docs/images/overview-light.svg" width="480" alt="How Stock Mates works, in five stages. 1, data preparation, in code: SEC filings become company context, search indexes and XBRL facts. 2, research planning: an LLM reads the company context, never as evidence, and sets the questions and evidence needs. 3, evidence retrieval and preparation, in code: hybrid retrieval and financial calculations form a shared evidence pool. 4, report generation: an LLM structure planner organises the report around the pool, and an LLM writer reads the same pool and writes cited claims. 5, validation and publication, in code: checks, at most one repair, then a sealed receipt that replays offline. A draft that still fails is refused.">
</picture>

Code prints the reported XBRL figures and calculates the derived ones; the planning model's metric choices decide some
of the figures shown. Models can read some of them: the writer receives the derived figure lines (metrics such as free
cash flow, computed by code), a repair request can add the values of other figures, and the optional analysis step and
saved-report Q&A receive all of the report's figure lines. The structure planner and the writer work from the same
admitted filing passages. The initial company context guides planning, and its industry code also affects which figures
are selected; it is never cited as evidence.

**What is sent.** `report` sends the chat provider the ticker, company context, passages from the company's SEC filings,
the research plan and draft claims, and some figures: the writer receives the derived figure lines, a repair request can
add the values of other figures, and the optional analysis step receives all of the report's figure lines. `ask` sends
your question with the saved report's passages, all its figure lines and its research topics. The embedding provider
receives filing passages when a report is prepared, plus search queries, including your `retrieve` question; with a
local embedding model, embedding stays on your machine. The SEC receives your contact in the request header, and company
and filing numbers in the address. Opening a saved report sends nothing. If `OPENAI_BASE_URL` or `OPENAI_API_BASE` is set in your environment,
OpenAI requests, including your key, can go to that address, so unset both unless you intend this.

LangGraph runs these stages in a fixed order and checkpoints each step, so an interrupted run can resume from its
last completed step. Details: [System architecture](docs/architecture.md).

## Key engineering decisions

| Design decision | Why it matters |
|---|---|
| Context-aware research planning | Tailors research questions to each company's business model, disclosures and risks. |
| Hybrid retrieval | Combines keyword precision with semantic similarity. |
| Shared evidence pool | Gives the structure planner and the writer the same factual foundation. |
| Deterministic financial calculations | Computes financial metrics in code from structured XBRL data, not in a model. |
| Validation and bounded repair | Checks claims against admitted evidence, with at most one repair per stage. |
| Evidence traceability | Preserves evidence and calculation inputs for inspection and offline replay. |
| Checkpointing and recovery | Resumes interrupted runs without resending a completed paid model call; a run interrupted during a paid call is refused, not retried (18 of 18 offline recovery tests pass). |

## Evaluation results

The evaluation covers 12 US development companies (companies used while building Stock Mates), one report each,
evaluated on 19–20 December 2026. Performance on held-out companies has not yet been established.

### Factual accuracy and evidence integrity

| Metric | Result | What it measures |
|---|---:|---|
| Numerical accuracy | **99.4%** | Owner-adjusted upper estimate: 358 of 360 sampled monetary figures counted correct. |
| Claim support | **98.9%** | Owner-adjusted estimate: 356 of 360 sampled claims supported by filing evidence or justified inference. |
| Citation integrity | 12/12 | Reports whose citations all resolve to sealed evidence and whose receipts replay offline. Checked by code. |
| Citation faithfulness | 96/96 | Sampled claims screened against their cited evidence by an automated judge. The judge is uncalibrated, so this is a screen, not a measurement. |

**How the results were verified.** Automated checks came first. The project author then manually verified selected
items against the original SEC filings, assisted by GPT Astra in ChatGPT (medium reasoning effort), and made every
final judgement. The review covered:

- All 37 figures the automated checker rejected, and 24 accepted figures used as controls.
- All 13 claims the automated audit found unsupported.
- Three complete research reports.

Most automatically accepted items were not independently reviewed, so adjusted estimates may be optimistic.

### Targets missed

The project set its own targets for this evaluation. The claim-support target applies to the automated score, not to the
owner-adjusted 98.9%. Three were missed:

| Measure | Target | Result |
|---|---|---|
| Automated claim support, before owner review | at least 97% | 96.4% (347 of 360) |
| First-attempt completion | at least 95% | 91.7% (11 of 12) |
| Whole-report review | no material errors | two material errors across three whole-report reviews |

Both material errors led to [targeted fixes](#evaluation-driven-improvements); the evaluation was not rerun in full.
Method, automated scores and reconciliation:
[EVALUATION, current V3 results](docs/EVALUATION.md#current-v3-results).

### Question-level retrieval performance

All 96 development benchmark questions, run on 22 December 2026:

| Metric | BM25 | Dense | Hybrid (RRF) |
|---|---:|---:|---:|
| Hit@10 | 74.0% | 82.3% | **85.4%** |
| Recall@10 | 69.8% | 78.6% | **81.8%** |
| MRR@10 | 0.566 | 0.611 | **0.633** |
| Complete@10 | 65.6% | 75.0% | **78.1%** |

- **Hit@10:** questions with at least one relevant passage in the top 10.
- **Recall@10:** average share of a question's required facts found in the top 10.
- **MRR@10:** how highly the first relevant passage ranks.
- **Complete@10:** questions with every required fact found in the top 10.

Stock Mates uses evidence in three ways, and **this benchmark measures only the first**:

| Path | How it works |
|---|---|
| Direct question retrieval (`stockmates retrieve`) | Searches the filings with the question itself. |
| Report retrieval (`stockmates report`) | Searches with the research planner's topics and their own keyword queries. |
| Saved-report Q&A (`stockmates ask`) | Answers from evidence the report already holds, with no new search. |

Hybrid search has the highest observed result on all four metrics, three questions ahead of dense search on Hit@10.
Limits:

- **Development data only.** The questions cover 12 development companies, with no held-out confirmation or
  significance test.
- **Search scope.** Question search excludes the primary financial statements and some notes, which accounts for 9 of
  the 21 questions hybrid search leaves incomplete.
- **Partial human validation.** Relevance labels were AI-drafted and then corrected from the filing text. AI-assisted
  review with owner adjudication covered part of the set, not all 96 questions.
- **Possible label bias.** Scores rose from earlier runs because labels were corrected, not because search improved.
  Hybrid's own results prompted the last round of corrections, which could favour it.

Definitions, in-scope results and the correction history:
[EVALUATION section 16.4](docs/EVALUATION.md#164-v3-benchmark-question-retrieval-demonstrated-capability-diagnostic).

### Operational reliability and efficiency

| Metric | Result |
|---|---:|
| First-attempt completion | 11/12 (91.7%) |
| Completion after targeted fix and rerun | 12/12 |
| Mean model cost per completed report (11 reports) | USD 0.060 |
| Maximum model cost per completed report (11 reports) | USD 0.075 |
| Median wall-clock generation time (11 reports) | 4 min 15 sec |

The first-attempt failure came from a report structure planning bug, subsequently fixed and verified by a successful
rerun. Cost and time cover the 11 reports completed on the first attempt. Counting failed attempts, partly estimated,
model spend was USD 0.087 per completed report.

## Comparison with general-purpose AI models

An earlier evaluation, on 16 December 2026, compared Stock Mates with two general-purpose AI systems on the same 12
development companies and the same source material. **Plain Haiku 5.5** is the same model working as a general agent,
without the Stock Mates pipeline. **GPT-6.2 Astra** is a frontier model working the same way; its reports were
generated on 12 December 2026.

| Metric | Stock Mates + Haiku 5.5 | Plain Haiku 5.5 | GPT-6.2 Astra |
|---|---:|---:|---:|
| Claim support | **99.0%** | 94.7% | 92.2% |
| Blind numerical accuracy | 93.3% | 85.3% | **93.9%** |

Stock Mates had the highest observed claim support. Astra had the highest observed numerical accuracy, and both
general-purpose systems wrote more comprehensive and readable reports.

**These are not the current results above.** This comparison used automated Claude-family judges (claims audited at high
effort) and an unvalidated automated blind checker for figures, with no owner adjustment, so its numbers cannot be
compared with 99.4% or 98.9%. It makes no claim of statistical superiority. Method and full results:
[EVALUATION section 16.1](docs/EVALUATION.md#161-table-a-the-bench-v13-scorecard-9fb37d53-16-dec-2026).

## Evaluation-driven improvements

Manual review of complete reports found two material errors that automated validation had missed.

| | Financial metric misclassification | Incorrect numerical scale |
|---|---|---|
| **Finding** | An after-tax adjusted earnings figure was presented as operating income. | A conversion rate was reported at an incorrect scale, resulting in a 1,000× error. |
| **Root cause** | A standard XBRL tag did not reflect the issuer's actual financial presentation. | A numerical value was extracted without preserving the governing table's unit context. |
| **Engineering fix** | Cross-check operating income against the issuer's financial statement row label and exclude conflicting values from calculations. | Detect and withhold sentences containing unscaled amounts copied from applicable financial notes tables. |
| **Outcome** | The conflicting metric is identified and shown as a presentation note, not as operating income. | The incorrect statement is withheld, potentially removing other correct information in the same sentence. |

Targeted checks confirmed the fix on both affected reports. All 12 evaluation reports still opened, a zero-cost rerun
of their stored inputs refused none, and all 42 previously correct scale conversions were preserved. This was not a
full rerun: the evaluation results above are unchanged and predate the fixes.

Details: [EVALUATION section 16.10](docs/EVALUATION.md#1610-after-the-refresh-two-findings-three-fixes-and-a-post-fix-check).

## AI-assisted development

I built Stock Mates as a solo developer using Claude Code and OpenAI Codex. I proposed the core architecture, including company context, LLM-based research planning and evidence-grounded report generation.

One of my biggest lessons was learning when to challenge AI-generated proposals and when to say no. Understanding the plans and implementations helped me identify incorrect assumptions, remove unnecessary complexity and make better engineering decisions.

I use Claude Duet and Claude Projects to coordinate development, GitHub Issues as the single source of truth for tasks and GitHub Projects as the roadmap. My workflow combines specification, implementation, fresh-context AI review and evidence-based evaluation.

[How I work with AI coding assistants →](docs/ai-assisted-development.md)

## Sample report

The sample is a research report on Rocket Lab (NASDAQ: RKLB), from its FY2025 annual report and its
2026 quarterly SEC filings through Q3.

- **[View the sample report](examples/sample-report.md)** — Read the generated report alongside its supporting
  financial figures and cited filing passages.
- **[Follow the evidence walkthrough](docs/evidence-walkthrough.md)** — Trace a reported figure, a calculated metric,
  a withheld sentence and a narrative claim back to their sources.

| Check | Result |
|---|---:|
| Reported figures matched to filing data | 35/35 |
| Calculated figures independently recomputed | 12/12 |
| Narrative amounts matched to cited passages | 57/57 |
| Offline receipt replay | Passed |

The report was generated on 21 December 2026 with Claude Haiku 5.5 and is presented as generated. Four known
limitations:

- The optional analysis step was not completed, so the report has no analysis paragraphs.
- Two risk statements incorrectly identify the source quarter.
- One sentence repeats the filing's wording that the share price exceeded the conversion price "by 130%"; the
  contract's test is a price above 130% *of* the conversion price.
- The evidence view labels the convertible notes alone as total long-term debt, so the calculated net cash is too high
  by less than 0.1%.

The sample's original receipt and filing files are not distributed, so its replay cannot be repeated from this
repository. The Quickstart replays a synthetic report instead.

It is a development example (a company used while building Stock Mates), not a held-out result and not a benchmark.
Verification details: [EVALUATION section 11](docs/EVALUATION.md#11-the-sample-report-check).

## Quickstart

You can explore the CLI and run offline verification without an API key. You need:

- Python 3.11.16 or a newer 3.11 patch.
- [uv](https://docs.astral.sh/uv/) 0.12.18.
- Git.

### Install and check your environment

```sh
git clone https://github.com/junchenw/stock-mates-rag-langgraph-demo.git
cd stock-mates-rag-langgraph-demo
uv sync --locked
uv run stockmates --help
uv run stockmates init
uv run stockmates doctor
```

`init` copies `.env.example` to `.env` and never asks for, writes or prints a key. `doctor` lists each setup check and
how to fix it. Neither makes a network or model call. On a fresh clone `doctor` exits with code 2 and lists what is not
configured yet. This is expected; the offline tests below still work.

### Run the offline test suite

```sh
uv sync --locked --extra dev
uv run python -m pytest -q -p no:cacheprovider
```

The tests need no key and no network: network access is disabled during testing.

### Verify receipt replay

This test creates a synthetic report, seals its evidence, replays it and opens the verified report:

```sh
uv run python -m pytest -q -p no:cacheprovider tests/test_report_receipt_open.py -k replays_a_fresh
```

Output from a fresh clone: [CLI transcript](docs/cli-transcript.md). On Windows 10 or 11, install uv and Git with
`winget` and run the same steps in PowerShell, with the artifacts folder an absolute path outside OneDrive.

> **Not financial advice.** Stock Mates is informational research software. It places no trades or orders,
> manages no portfolio, and never tells you to buy, sell or hold. Reports can be wrong or incomplete; read the
> filings they cite. See [DISCLAIMER.md](DISCLAIMER.md).

## Generate and explore a research report

Set up the four required settings in `.env` first ([configuration guide](docs/development/configuration.md)). The model
providers you choose bill you directly.

**Generate a report.** This downloads the filings, runs the pipeline and shows each stage's time and token usage:

```sh
uv run stockmates report RKLB
```

**Read it and inspect the evidence.** Opening a saved report makes no model call. `--evidence` adds every supporting
figure, cited passage and withheld-sentence note:

```sh
uv run stockmates open RKLB
uv run stockmates open RKLB --evidence
```

**Search the prepared filings.** This shows the top passages with their keyword, meaning and fused ranks. It makes no
chat-model call and embeds the question once, billed only with a paid embedding provider:

```sh
uv run stockmates retrieve RKLB "What are the main risks to future growth?"
```

**Ask about a saved report.** The answer cites the evidence the report already holds and makes one chat-model call:

```sh
uv run stockmates ask RKLB "What are the main drivers of revenue growth?"
```

**Verify a report offline.** This replays the report's deterministic steps from its retained sources, with no model
call. Receipts are saved in `report-receipts` inside your artifacts folder by default:

```sh
uv run stockmates verify-receipt <receipt-file>
```

## Limitations and future development

| Area | Current limitation |
|---|---|
| Evaluation scope | Covers 12 development companies. Generalisation to unseen companies is not established. |
| Evaluation methodology | LLM judges and targeted AI-assisted manual reviews may introduce bias or miss errors. |
| Retrieval completeness | Relevant filing passages may be missed, limiting the evidence available to the writer. |
| Factual correctness | Number and citation checks cannot guarantee that every metric, interpretation or claim is correct. |
| Report completeness | General-purpose models showed stronger coverage and readability in the earlier comparison. |
| Analysis availability | Reports can be generated without the optional analysis section if that stage fails or is skipped. |
| Data coverage | English-language US SEC filings and single-company research only. Market prices, news and analyst estimates are excluded. |

Stock Mates is an experimental research engineering project. Its outputs require human review before being relied
upon for financial decisions.

### Future development

Next steps are better retrieval recall, keeping financial context attached during document processing, stronger claim
validation and evaluation on held-out companies.

## Technical documentation

| Document | What it covers |
|---|---|
| [System architecture](docs/architecture.md) | Orchestration, retrieval, financial data, validation and failure recovery. |
| [Evaluation](docs/EVALUATION.md) | Current results, method, limitations and the historical record. |
| [Evidence walkthrough](docs/evidence-walkthrough.md) | Tracing figures and claims in the sample report back to their sources. |
| [AI-assisted development](docs/ai-assisted-development.md) | How AI coding assistants are used in planning, implementation, review and testing. |
| [Configuration guide](docs/development/configuration.md) | Model providers, embeddings and environment settings. |

## Repository and contributions

This repository is a curated export of a private development repository. Exports are checked for secrets, private
identifiers, local paths and broken links. Issue numbers in source code refer to the private tracker.

Pull requests on product code are not accepted, because a fix must land in the private source to survive the next
export. Report security issues privately, not in a public Issue.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of Conduct](CODE_OF_CONDUCT.md) ·
[Citation](CITATION.cff)

## Author

**Junchen Wang** — Senior Data Scientist ([GitHub](https://github.com/junchenw),
[LinkedIn](https://www.linkedin.com/in/junchen-wang/))

Interested in applied machine learning, retrieval-augmented generation, agentic AI and trustworthy AI systems.

Stock Mates is an independent engineering project designed and developed by Junchen Wang.

## License

Copyright 2026 Junchen Wang. Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE).
