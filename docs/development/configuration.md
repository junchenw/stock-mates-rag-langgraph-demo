# Configuration

The CLI reads its settings from the environment and from `.env` in the repository root. `stockmates init` copies
[`.env.example`](../../.env.example) to `.env`, which lists every setting with a comment. This page explains the settings
you need to generate a report; the optional ones work with their defaults. Run `stockmates doctor` after each change. It
names every missing setting and how to fix it, and it makes no network or model call.

Never commit `.env`. The CLI never asks for a key and never writes or prints one.

## The four required settings

| Setting | What to put there |
|---|---|
| `STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT` | An existing absolute folder **outside** the repository. Filings, search indexes and saved reports go inside it. |
| `STOCK_MATES_SEC_USER_AGENT` | Your contact for SEC EDGAR's fair-access rule: `"Your Name your.email@example.com"`. |
| `STOCK_MATES_LLM_MODEL` | The chat model: `anthropic/claude-haiku-5-5` or `openai/gpt-6-luna`. There is no default. |
| `STOCK_MATES_EMBEDDING_MODEL` | The embedding model: `openai/text-embedding-3-small`, `local/voyage-4-nano` or `local/qwen3-embedding-4b`. There is no default. |

Then uncomment the API key line of each provider you chose: `STOCK_MATES_ANTHROPIC_API_KEY` for Haiku, and
`STOCK_MATES_OPENAI_API_KEY` for GPT or OpenAI embeddings. Local embeddings need no key.

If a chosen model or its key is missing, the run refuses. Nothing falls back silently to another provider.

The optional settings (database path, report folder, timeouts, retries) work with their defaults. The developer-only
paid-check setting at the end of `.env.example` is not needed to generate a report.

## Choosing Haiku effort

With `STOCK_MATES_LLM_MODEL=anthropic/claude-haiku-5-5`, two settings choose how hard Haiku thinks:

- `STOCK_MATES_REPORT_PLANNER_EFFORT` covers both planner calls, research and structure.
- `STOCK_MATES_REPORT_WRITER_EFFORT` covers the writer and its repair.

Both accept `low`, `medium`, `high` or `max`, and both default to `medium`, which is what the published measurements
used. `low` is faster and cheaper but gives shallower reports and refused more runs in testing (see
[EVALUATION.md](../EVALUATION.md#8-experiments-that-failed-or-were-rejected)). `high` and `max` are untested. The
checks are the same at every effort. Changing either setting between starting a run and continuing it blocks
`stockmates continue`.

## Report switches

Two optional switches in `.env.example` change how reports are produced or shown. Both are on by default; set one
to `false` to turn it off.

- `STOCK_MATES_REPORT_HIGHLIGHT_RULES` changes only the readable view of a saved report. Its rules show calculated growth to
  one decimal and say it is calculated, write free cash flow's inputs so that their rounded difference gives the shown
  result, leave out a net cash or net debt line built on a single long-term debt total (it stays in the evidence view),
  and name a segment's non-revenue measure by its tag. The saved report and its checks are unchanged.
- `STOCK_MATES_REPORT_RELIABILITY_RULES` changes generation. It selects structure planner policy v8, which trims a
  structure repair that runs over its length limits, and writer section-tag rule v2, which re-files a claim tagged with
  the stem of a plan question's ID (the ID without its `q-` prefix or `-q` suffix) to that question's section instead
  of rejecting the draft. Each report records the policies it used, so a saved report replays the
  same way whatever this is set to.

## Local embeddings

A `local/...` embedding model runs on your own [llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server`
instead of OpenAI. It costs nothing per call.

| Setting | Model file (Q8_0 GGUF) | Put it in | Server flags |
|---|---|---|---|
| `local/voyage-4-nano` | `voyage-4-nano-Q8_0.gguf` from `MongoDB/voyage-4-nano-GGUF` on Hugging Face (about 0.37 GB) | `<artifacts root>/models/voyage-4-nano/` | `--pooling mean`, size `8704` |
| `local/qwen3-embedding-4b` | `Qwen3-Embedding-4B-Q8_0.gguf` from `Qwen/Qwen3-Embedding-4B-GGUF` on Hugging Face (about 4.3 GB) | `<artifacts root>/models/qwen3-embedding/` | `--pooling last`, size `8448` |

1. Install llama.cpp, for example `brew install llama.cpp`. Voyage-4-nano needs build b11729 or later.
2. Download the model file into its folder.
3. Start the server and leave it running while reports are generated. For Voyage-4-nano:

   ```sh
   llama-server -m <artifacts root>/models/voyage-4-nano/voyage-4-nano-Q8_0.gguf \
     --embedding --pooling mean --host 127.0.0.1 --port 8091 \
     --parallel 1 --ctx-size 8704 --batch-size 8704 --ubatch-size 8704
   ```

   For Qwen3-4B, use the other file, `--pooling last` and `8448` for the three sizes.
4. Set `STOCK_MATES_EMBEDDING_MODEL`. `STOCK_MATES_LOCAL_EMBEDDING_URL` (default `http://127.0.0.1:8091`) and
   `STOCK_MATES_LOCAL_EMBEDDING_MODEL_PATH` override the address and the file.

Before anything is embedded, the CLI checks the server. It must have loaded exactly that file (path and SHA-256),
have room for a full-size chunk, and embed a fixed probe to the pinned reference vector. A wrong file, wrong pooling
or too small a batch refuses with a named `dense_local_*` code before any paid call. Each embedding model has its
own index, so switching models builds a new index and never mixes vectors.

The reference vectors were captured on llama.cpp build b12110. If a newer build makes every report refuse with
`dense_local_pooling_mismatch`, re-pin once with the server running as shown:
`uv run stock-mates-embedding-repin --model local/voyage-4-nano`. It pins the new vector only if it stays close to the
shipped one and ranks fixed test passages correctly. It makes no paid call.

---

Copyright 2026 Junchen Wang. Licensed under the [Apache License 2.0](../../LICENSE); see [NOTICE](../../NOTICE).
