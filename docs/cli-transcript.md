# CLI transcript

Unedited terminal output from a fresh clone of this repository (the last section and the notes in prose excepted), after `uv sync --locked`, with no API key and no
`.env` edits. Local paths are shown as `<clone>`. The [sample report](../examples/sample-report.md) is the output
of `stockmates open` and `stockmates open --evidence` on one saved report, below a short header.

## `uv run stockmates --help`

```text
usage: stockmates [-h]
                  {report,open,reports,continue,watchlist,doctor,init,retrieve,ask,verify-receipt,web}
                  ...

Stock Mates research reports in the terminal.

positional arguments:
  {report,open,reports,continue,watchlist,doctor,init,retrieve,ask,verify-receipt,web}
    report              generate a report for a ticker and wait for it
    open                open the latest report of a ticker, or a report by its
                        ID
    reports             list saved reports and recent runs
    continue            continue a safely interrupted run
    watchlist           list, add to or remove from the watchlist
    doctor              check setup and readiness
    init                create .env from .env.example (never asks for or
                        writes a key)
    retrieve            fresh search of a company's prepared SEC filings for
                        one question; no model answer
    ask                 answer one question from a saved report's stored
                        evidence (no new search)
    verify-receipt      replay one saved receipt file in full, offline (read-
                        only)
    web                 start the Workbench (same options as stock-mates-web)

options:
  -h, --help            show this help message and exit
```

The `web` command in this list starts the Workbench web app, which is not included in this CLI-only copy: here it
only reports that the Workbench is not included. Every other command works.

## `uv run stockmates init`

```text
Created <clone>/.env from .env.example (readable by you only).
Fill in these settings in .env (or set them in the environment):
  STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT  an existing absolute folder outside the repository
  STOCK_MATES_SEC_USER_AGENT           "Your Name your@email" (the SEC requires a contact)
  STOCK_MATES_LLM_MODEL                one of (there is no default):
    anthropic/claude-haiku-5-5  needs STOCK_MATES_ANTHROPIC_API_KEY
    openai/gpt-6-luna  needs STOCK_MATES_OPENAI_API_KEY
  STOCK_MATES_EMBEDDING_MODEL          one of (there is no default):
    local/qwen3-embedding-4b  needs a running llama-server and STOCK_MATES_LOCAL_EMBEDDING_MODEL_PATH (see docs/development/configuration.md, Local embeddings)
    local/voyage-4-nano  needs a running llama-server and STOCK_MATES_LOCAL_EMBEDDING_MODEL_PATH (see docs/development/configuration.md, Local embeddings)
    openai/text-embedding-3-small  needs STOCK_MATES_OPENAI_API_KEY
Provider keys go in .env or the environment; stockmates never asks for them.
Then run: stockmates doctor
```

## `uv run stockmates doctor`

```text
✓ .env git-ignored: ignored and not tracked
✓ .env permissions: owner only
✗ Models: STOCK_MATES_LLM_MODEL is not set. Stock Mates has no default model; pick one of the report models in src/stock_mates/llm/model_profiles.json: anthropic/claude-haiku-5-5, openai/gpt-6-luna.
STOCK_MATES_EMBEDDING_MODEL is not set. Stock Mates has no default embedding model; pick one of: local/qwen3-embedding-4b, local/voyage-4-nano, openai/text-embedding-3-small.
✓ Provider keys: present for the selected models
✗ Data folder: STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT is not set. Use an absolute folder outside the repository.
✗ SEC contact: Set STOCK_MATES_SEC_USER_AGENT to "Your Name your@email" (the SEC requires a contact).
✗ Report folder: Report generation stays off until the checks above pass (or set STOCK_MATES_REPORT_RECEIPT_DIRECTORY).
✓ Database: <clone>/data/stock_mates.sqlite3
✓ Workbench: not included in this copy; the CLI is complete without it.
Not ready: fix the ✗ items above, then run `stockmates doctor` again.
```

`doctor` exits with code 2 here because no model, data folder or SEC contact is set yet; it names each missing
setting and its fix. It makes no network or model call and never prints a key.

## `uv run stockmates retrieve --help` and `uv run stockmates ask --help`

```text
usage: stockmates retrieve [-h] [--top TOP] [--json] symbol question

Runs one research question through hybrid search (one BM25 query over every
substantive question word, one dense query, RRF) over the filings an earlier
`stockmates report` prepared, and prints the top passages with their keyword,
meaning and fused ranks. One local query embedding; no language-model call;
nothing is saved. Questions are at most 512 bytes; a question with no
searchable words searches "risk". It does not answer: use `stockmates ask` for
that.

positional arguments:
  symbol
  question

options:
  -h, --help  show this help message and exit
  --top TOP   passages to show, 1-10 (default 10)
  --json      every ranking in full, with locators, and the report's original
              keyword and fused rankings as a baseline
```

A note on the help text above, which is the command's output verbatim: `retrieve` makes no chat-model call, but it
does embed the question once, with whichever embedding model `STOCK_MATES_EMBEDDING_MODEL` selects. That is a local
model for the `local/...` options and a paid provider call for `openai/text-embedding-3-small`, so "local" in the
help line describes the first case only.

```text
usage: stockmates ask [-h] [--json] reference question

Answers one question from the evidence a saved report already holds, citing
it. No new retrieval, no conversation: each question is answered on its own.
One model call.

positional arguments:
  reference   a ticker (its latest report) or a report ID
  question

options:
  -h, --help  show this help message and exit
  --json
```

## `retrieve` and `ask` on synthetic fixtures

The two commands need a prepared company (`retrieve`) or a saved report (`ask`), which a fresh clone does not have.
The output below comes from the test suite's own synthetic fixtures: a made-up company (`EXMPL`) with a three-passage
filing and a sealed fixture report. The `ask` answer is a canned reply from a mocked model, so the answer text and
its token counts are fixture values, not a model's output. Everything around them is the commands' real output:
the ranks, the citation resolution, the sources and the notice. No network access, chat-model call or paid embedding call was made.

`uv run stockmates retrieve EXMPL "Which supplier contracts carry the most risk?" --top 3`

```text
EXMPL: hybrid search of the prepared filings (no model answer, nothing saved)
Evidence cutoff: 2026-10-09T00:00:00.000000Z
Filings searched: 10-K filed 2026-01-01 (period 2025-12-27); 3 passages in scope
Question: Which supplier contracts carry the most risk?

 1. 10-K filed 2026-01-01 (period 2025-12-27) · Item 1. Business › Item 1A. Risk Factors
    ranks: fused 1 · keywords 1 · meaning 3   [fff630d04acf]
    Supplier contracts may end early and raise costs.
 2. 10-K filed 2026-01-01 (period 2025-12-27) · Item 1. Business
    ranks: fused 2 · keywords 2 · meaning 2   [cf7b755c71b1]
    Enterprise software contracts with large customers.
 3. 10-K filed 2026-01-01 (period 2025-12-27) · Item 1. Business › Item 7. Management Discussion
    ranks: fused 3 · keywords — · meaning 1   [2c032f250026]
    Contract revenue grew during the year.

Ranks: keywords = BM25 over every question word; meaning = the dense query; fused = their RRF. Use --json for every ranking in full, with the report's keyword and fused rankings as a baseline.
```

The third passage has no keyword rank because the keyword query did not match it; the dense ranking alone found it, and ranked it first.

`uv run stockmates ask <report ID> "What does the company sell?"`

```text
The company sells enterprise software contracts. [P1]

This report is informational research only, is not financial advice, and is not an instruction to trade.

Sources:
  [P1] 10-K (period 2025-12-27) · Item 1. Business
      Enterprise software contracts.

Tokens: 1,200 in, 80 out
```
