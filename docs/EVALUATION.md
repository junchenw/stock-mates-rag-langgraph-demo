# Evaluation: what was measured, and what wasn't

How Stock Mates reports are evaluated, the results so far and their limits. Start with the
[current V3 results](#current-v3-results); you do not need the older sections to follow them.

**What is published.** The evaluation tooling, the answer keys and the scored reports stay in the private source
repository; only the method and the totals are here. This page names no answer-key company and quotes no answer-key
content or filing figure; the sample report it links to (section 11) does name its issuer, a development case. The three companies of the model comparison in section 12 are named there and in section 13,
where they are the regression set; none is in any answer-key set. The unseen companies of section 13 are named by code
only.

**Numbers like #1396** refer to the private tracker, so you can match them to code comments. They are not links, and
this repository's own Issues use a different sequence.

## Current V3 results

**The run.** 12 US development companies (companies used while building Stock Mates), one report each, 19–20 December
2026. The targets come from qs-v2, the project's written standard for this evaluation. There is no held-out result, so
nothing here shows how V3 performs on companies it was not built on.

| What was measured | Result | Target | Outcome |
|---|---|---|---|
| Figure accuracy, human-adjusted (not blind) | **0.994** (358 of 360), an upper estimate, reconciled 21 Dec 2026; no bound was computed. Value of record: 0.997, lower bound 0.992 | at least 0.97 | Met, judged on the value of record |
| Figure accuracy, automated blind check | 0.897 (lower bound 0.853) | none of its own: the target applies to the adjusted value | Shown for comparison |
| Claim support, automated audit | 347 of 360, 0.964 (lower bound 0.938) | at least 0.97 | **Missed** |
| Claim support, after owner review | 356 of 360, 0.989 | none: not a target value | Shown for comparison |
| Reports that open and replay offline | 12 of 12 | all | Met |
| Citation faithfulness | 96 of 96 sampled claims | none: an uncalibrated screen | Screen only |
| Reports completed on the first try | 11 of 12 | at least 0.95 | **Missed** |
| Owner's read of three whole reports | two material errors, one each in two reports | none | **Missed** |
| Model cost per report, the 11 completed on the first try | mean USD 0.060, maximum USD 0.075; USD 0.087 with failed attempts, partly estimated | mean at most 0.10, maximum at most 0.15 | Met |
| Time per report, the same 11 | median 4:15 | median at most 6:00 | Met |

**How it was checked.** 30 figures and 30 claims were sampled from each report. Automated checks judged them first. The
owner then reviewed selected items against the SEC filings with GPT Astra (medium reasoning effort) assisting, and made
every verdict: all 37 rejected figures, 24 accepted figures used as controls, all 13 claims found unsupported, and three
whole reports. The other accepted items were not reviewed and count as correct, so the adjusted values may be
optimistic. The first-try miss was a bug, fixed afterwards; the rerun completed.

**Two different citation checks.** Citation *integrity* is checked by code: every citation resolves to sealed evidence
and the receipt replays. Citation *faithfulness* asks a model whether the cited passage means what the sentence says;
that judge is not calibrated, so its result is a screen, not a measurement.

**What was fixed.** One report showed an after-tax adjusted earnings measure as operating income; the other stated a
conversion rate 1,000 times off. Code changes now cover both cases, and targeted checks passed on the affected reports. The
second error is withheld, not corrected, and other scale errors can still get through (known limits, section 16.10).
The full evaluation was not rerun, and the results above predate the fixes.

**Question retrieval, measured separately.** On 96 development questions, hybrid search finds an accepted passage in the
top 10 for 82 and complete evidence for 75 (22 December 2026). This tests direct question search only, not the
planner-driven search reports use, nor Q&A on a saved report. The labels were corrected after earlier runs, the last
time prompted by hybrid's own results; the gain over earlier scores comes from those corrections, not from better search
(section 16.4).

**Two standards, never mixed.**

- **qs-v1** is the first written standard. It asks whether reports are ready to use, so it also covers how much a report
  includes and how it reads. It judged an earlier V3 run, bench-v1.3 (16 December 2026), which is
  **not ready under qs-v1**: it missed the targets for number accuracy (0.950 owner-adjusted, 0.933 blind, against 0.97)
  and core coverage (0.602 against 0.80).
- **qs-v2** (19 December 2026) asks a narrower question: does the engineering hold up on retrieval, factual accuracy,
  evidence integrity, and cost and reliability? It was written after bench-v1.3 showed a coverage shortfall, so it is
  never applied to that run, and it does not say whether reports are ready to use. Coverage, readability and insight
  are not measured under it.

**Where to read more**

| For | Read |
|---|---|
| Full results, bounds and the owner review | [16.9](#169-the-v3-baseline-refresh-under-qs-v2-20-dec-2026) |
| How 99.4% was reconciled | [16.11](#1611-reconciliation-of-the-figure-accuracy-estimate-21-dec-2026) |
| The two material errors, the fixes and known limits | [16.10](#1610-after-the-refresh-two-findings-three-fixes-and-a-post-fix-check) |
| Question retrieval and label corrections | [16.4](#164-v3-benchmark-question-retrieval-demonstrated-capability-diagnostic) |
| Comparison with general-purpose models | [16.1](#161-table-a-the-bench-v13-scorecard-9fb37d53-16-dec-2026) |
| Judges, calibration and what you cannot reproduce | [16.7](#167-method-calibration-and-what-you-cannot-reproduce) |
| The sample report's own checks | [11](EVALUATION.md#11-the-sample-report-check) |

## Earlier results at a glance (historical)

Sections 1 to 10 and 12 to 15 stay as recorded for the version each one describes. Where those sections call something
"V3 work" or a "V3 hypothesis", section 16 says what happened. Section 11 covers the current sample report. Results from
different versions are not comparable.

| Question | Answer so far | Strength of evidence |
|---|---|---|
| Did the unified planner state more key facts than the pipeline it replaced (section 5)? | Yes: +4.50 key items per plan (one report for each of 3 held-out companies; 90% interval +2.69 to +6.31) | pre-registered, 3 held-out companies, one model family |
| Are claims supported by their own citations? | 126 of 128 sampled claims (98.4%) at baseline; 124 of 128 (96.9%) after writer v16 | judge model only, no human calibration |
| Do reports fail? | 0 failed runs in 24 per arm in the comparison | small sample |
| Can Haiku 5.5 inside Stock Mates keep up with a frontier model on its own? | On numbers and claim support, yes in three case studies, not confirmed on fresh companies (A2 failed, section 15.3); on insight, readability and completeness, no (section 12) | 3 companies, one report per arm, subjective judging |
| On unseen companies, does Haiku 5.5 inside Stock Mates beat Haiku 5.5 alone? | No on completeness, insight, readability and numerical accuracy; yes on fully supported claims (section 13), not confirmed on fresh companies (A1 failed, section 15.3) | pre-registered, 3 unseen companies, no significance claim |
| Does question retrieval find the right passage? | V2: 45 of 55 development questions in the top 10, the same as dense alone, with the first right passage ranked higher; on 8 held-out questions the pre-registered check held (MRR@10 0.625 against 0.385 for the original hybrid, same recall), and dense alone found one more (section 14) | development data the retrieval was tuned on, and 8 held-out questions |
| Does a report state the facts its answer key lists? | Between two fifths and half: 34 of 87 development items, 33 of 66 on held-out keys; most development misses happen before the writer (section 14.4) | deterministic ladder; 4 and 3 reports |
| Do report claims hold up on held-out keys? | 89 of 90 sampled claims supported by the filings after a full-filing audit; 85 of 90 figures supported, inconclusive against 0.97 (section 14.5) | 3 reports; judge models only; claim support, not citation accuracy |
| V2.1, on three fresh companies: how does Stock Mates compare with the same model alone and with Astra? | Fewer model calls, fewer output tokens and fewer total tokens processed than plain Haiku, with fresh input shown (302,374 against 166,657 per report: Stock Mates' is higher); higher claim support than Astra on less complete reports; no claim-support comparison with plain Haiku (A1 and A2 failed); rated less complete, less insightful and less readable than both other arms on every company (section 15) | pre-registered, 3 fresh companies, no significance claim |
| bench-v1.3 (16 Dec 2026): is it ready? | **Not ready under qs-v1**: number accuracy 0.950 owner-adjusted and 0.933 blind against 0.97, core coverage 0.602 against 0.80; citation faithfulness is a screen only; claim support 0.990 against 0.97; 24 of 24 completed and verifiable, lower bound 0.883, beside a 0.95 target (section 16.1) | 24 reports, development set, no held-out verdict |
| Is a report useful for decisions? | Not measured, and not claimed | — |

## 1. What is evaluated

A report is made by a fixed stage loop (see [architecture.md](architecture.md)). Three chat-model calls (the
planner's research and structure stages and the writer) produce text; everything between them is deterministic
code. Evaluation therefore asks two separate questions: **does the report state the facts it should** (recall),
and **does each claim say only what its citation supports** (faithfulness).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/evaluation-method-dark.svg">
  <img src="images/evaluation-method-light.svg" width="640" alt="Evaluation method: answer keys (14 keys, 308 items: 4 calibration, 7 development, 3 held-out) and a pre-registration are frozen by hash; two pinned commits run on the same model; deterministic code scores the receipts, and the #1122 held-out comparison used only that scoring; a blind judge model is a separate faithfulness evaluation; the pass rule and the A/A noise band give pass, fail or inconclusive.">
</picture>

## 2. What is measured

- **Recall (R): items stated.** For each evaluation company an answer key lists the facts a careful report should
  state from those filings. R counts how many key items a report states.
- **Key passage cited.** How many key items have a filing passage holding them that at least one claim cites. It is
  counted at the evidence-pool stage and does not require the citing claim to state the item, so it is **not a
  subset of R** and can be larger than R. (The comparison's readout labels it "cited correctly".)
- **Figure reach (F).** How many key figures the report states from the filings' structured data.
- **Claim faithfulness.** For a random sample of claims, whether each claim's own cited passages support it: same
  direction, metric, period, segment, numbers and dates, and no firmer certainty than the source.
- **Failed runs.** Runs that end without a report.
- **Usage.** Input and output tokens per report, from the receipts.

## 3. How the answer keys are made and protected

- **Made from the filings, then reviewed by a person.** Each key is drafted from that company's filing text under a
  fixed method: AI subagents that may only read the packet and write the draft, one per filing group, then a blind
  merge into one-fact items. Every anchor is validated in code against the filing text, and the anchors the
  drafters got wrong are hand-checked against the packet by AI subagents. The owner then reviewed the keys and
  approved them before they were frozen. The packets list mechanical items, which biases keys toward them; that
  bias is recorded.
- **Frozen.** Keys are frozen by SHA-256 before the runs they score (set v2 since #1316: 14 keys, 308 items).
- **Split by use.** 4 calibration keys (the scoring rules were tuned on them), 7 development keys (they may guide
  changes) and 3 **held-out** keys, which are never used for tuning and are read only as totals. A key whose totals
  informed a decision moves out of the held-out class.
- **Pre-registered.** Each paid comparison fixes its sample, metrics and pass rule by hash before its first model
  call.
- **Scored by code.** Scoring is deterministic code reading the receipts; the held-out comparison in section 5 used
  no judge. Where a judgment is needed (section 4), a judge model runs blind to which arm produced the claim.

So the two instruments differ: the **answer keys** (recall) are human-reviewed, while the **faithfulness** judge in
section 4 is a model with no human calibration, because its planned human-label check was not run.

## 4. Result A: claim faithfulness (#1396, 2026-11-22; re-measured in #1398)

*Historical: an earlier version, not a V3 result.*

| | Baseline (#1396) | After the depth change (#1398) |
|---|---|---|
| Material | 16 reports, 4 development companies, Haiku 5.5 writer | 16 reports per gate, same companies, Haiku 5.5 writer |
| Sample | 128 claims, 8 per report, pre-registered seed | 128 claims per gate |
| Judge | Claude Sonnet 5.5 at medium effort, blind to arm and to planted errors | same judge and rules |
| **Supported** | **126 of 128 (98.4%)**, 90% cluster interval 96.9–100% | gate 1: 127 of 128; gate 2: 126 of 128 |
| Not supported | 2, both Partly (an added inference; an ordering the passage doesn't show) | — |

After writer v16 (#1432, section 9) the same judge found 124 of 128 claims supported (96.9%), with 18 of 20 planted
errors caught, exactly at the 90% validity floor.

The verdicts are Supported, Partly and Unsupported; Partly counts as not supported. How far the judge can be
trusted was checked four ways:

| Check | Bar | Result |
|---|---|---|
| Planted one-term errors (direction, metric, period, segment) | ≥ 90% caught | 17 of 17 |
| Second judge run (Sonnet 5.5, medium), 60 items | ≥ 85% agreement, κ ≥ 0.6 | 58 of 60 (96.7%), κ 0.91 |
| Valid verdicts | ≥ 98% | 238 of 238 |
| Claude Opus 5.5 audit at high effort, 30 Supported verdicts | ≥ 27 of 30 | 28 of 30 |

**Limits.** This is a model-only result. An independent AI reviewer labelled a 30-card sheet and agreed with the judge on 27
of 30, but only 3 of 6 on a group of deliberately hard claims. In all three disagreements the judge accepted drift
in a secondary detail (an added qualifier, a dropped "attempt", an added causal link). So the judge catches core
errors, and **98.4% may overstate faithfulness** at the level of secondary details. The judge (Claude Sonnet 5.5)
is from the same model family as the writer (Claude Haiku 5.5), and so is the audit model.

## 5. Result B: end-to-end comparison on held-out keys (#1122, 2026-11-21)

*Historical: an earlier version, not a V3 result.*

Two pinned commits of the private source were compared: **84238a97** (the earlier pipeline, five model call sites)
and **bff4bfc4** (the unified planner, two call sites). The comparison used 3 held-out companies with 8 runs
("plans") per company per arm, Claude Haiku 5.5 at medium effort, and local embeddings.

Each metric is counted **per plan**: one report for each of the 3 held-out companies, summed over those 3 reports,
then averaged over the 8 plans. So R = 18.38 means about 18 key items stated across three reports, not per report.

The pass rule was **no regression**: the 90% interval's lower end at or above −3.5 items per plan, no company falling
by more than 2.5 standard errors, and no rise in failed runs. A **gain** is claimed only when the interval's lower
end is above 0 *and* the delta stays above 0 with the best company removed.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/heldout-results-dark.svg">
  <img src="images/heldout-results-light.svg" width="640" alt="Held-out comparison, unified minus earlier pipeline, per plan: items stated +4.50 (90% interval +2.69 to +6.31, gain demonstrated), key passage cited +1.50 (−0.28 to +3.28, inconclusive), figure reach +3.50 (+2.93 to +4.07, gain demonstrated). All clear the −3.5 no-regression floor.">
</picture>

Each point is the change and each whisker its 90% interval; the table below lists them. The gains in R and F are
demonstrated. The gain in key passages cited is inconclusive: its interval includes zero.

| Metric (items per plan) | Earlier | Unified | Delta | 90% interval | Verdict |
|---|---|---|---|---|---|
| R, items stated | 13.88 | 18.38 | +4.50 | +2.69 to +6.31 | no regression; gain demonstrated |
| Key passage cited | 34.38 | 35.88 | +1.50 | −0.28 to +3.28 | no regression; gain inconclusive |
| F, figure reach | 6.00 | 9.50 | +3.50 | +2.93 to +4.07 | no regression; gain demonstrated |
| Failed runs | 0 of 24 | 0 of 24 | 0 | | no regression |

| Arm | Model calls | Input tokens | Output tokens |
|---|---|---|---|
| Earlier | 122 | 7,291,860 | 1,900,241 |
| Unified | 99 | 7,943,029 | 2,037,237 |

That is about 330,000 input and 85,000 output tokens per report on the unified pipeline, with 19% fewer model
calls. One unified-arm attempt failed a writer safety check and its retry completed; it is not in the table. The
unified pipeline was adopted on this result.

**Limits.** Three held-out companies is a small set: the per-company deltas vary, and one company contributes most
of the recall gain. One model family was used. No later end-to-end comparison on held-out keys has been run;
section 9 lists what changed since and how each change was checked.

## 6. Noise: why small differences are not claimed

LLM output varies between runs of identical code. Every comparison therefore states how often **identical code
would pass its own rule** (the A/A pass rate) before it runs:

| Rule | A/A pass rate |
|---|---|
| Section 5's fixed −3.5 margin, its three gated metrics together | about 79% |
| The same fixed margin at 4 companies / at 7 companies | about 83% / about 62% |
| The current rule, −1 item per plan per company, recall at 4 / at 7 companies | about 90% / about 95% |
| An earlier rule ("the gain exceeds the spread and most companies don't fall"), retired | about 40% |

In the faithfulness sample, two arms with no code change differ by about ±3 points. A result inside these bands
is reported as inconclusive, not as an improvement.

## 7. When a paid comparison is required

Paid runs are used only where they buy information:

- **A model change** (model, provider, effort, generation parameters or embedding model of any stage) or an
  **architecture change** (adding, removing, merging or splitting a model call or stage, changing a call's schema,
  feeding a call a new kind of input, or adding or removing a repair path) needs a paid, pre-registered comparison.
  When it is unclear which, it counts as an architecture change.
- **Everything else** (prompt wording, validation, repair, numeric and citation rules, evidence pool and
  figure-line code) is decided at zero model cost. It uses a deterministic replay over stored receipts or stored
  first drafts, with a base-against-base replay as the control, or stand-in drafts on development keys, plus a code
  review.

## 8. Experiments that failed or were rejected

Each of these was measured and stopped, most at zero model cost, so the same idea is not tried again without new
evidence.

| Idea | Result | Outcome |
|---|---|---|
| Word-overlap check that a cited passage supports its claim (#984) | flagged 87 of 427 clean held-out claims, against a 6% false-positive gate | dropped before any paid call; a period check from the same Issue passed (0 of 427) and was kept |
| Planning a missing quarter from an earlier period (PR #1170) | the newer period stayed a gap in 2 of 2 runs; the cause was a filing layout | not adopted |
| A must-have floor for planned needs (#1256) | spike, re-spike and re-rank probe all stopped (re-rank 0 of 8, 3 needed) | closed: the items were lost before the pool |
| Many narrow queries instead of a few broad topics (#1266) | replacing topics: 18 of 40 pools admitted fewer key items | closed: the binding limit is the pool's size budget, not search reach |
| A larger evidence pool (#1270) | +13.75 key items admitted (90% interval +11.38 to +16.12) | rejected on cost: about 6 times the cost per report at the model's long-prompt price step |
| A section map in annual-report order (#1265) | labelled 45 to 55% of the chunks the current rules label | closed at zero spend |
| Writer-planned needs (#1280) | stand-in gate +2.0 against a +3 floor, spread 4 | stopped before its paid check |
| Judge-credited "stated" items (#1283) | sensitivity 27 of 40 against a bar of 36: the judge never saw code-printed figures | replaced by a judge that sees them (39 of 40) |
| Lower model effort for speed (#844) | writer low: 5 of 16 runs failed, medium 0 of 16 | medium stays the default; call time tracks output tokens, so caching gave about zero wall-time gain |
| Prompt caching for reports (#1260) | adopted for question answering (cost per question −82.1%) | report calls stay uncached |
| Derived-figure claims in the writer (PR #1418) | recall −2.38 items per plan (interval −4.36 to −0.39) against a −4 floor; claims dropped at the old claim cap rose from 6.7 to 11.4 per report | closed unmerged; the idea came back without the cap in #1398 |
| Table-local number scale (#1432, option b) | a zero-cost check over 498 filings: 23 of 47 newly accepted amounts were wrong | rejected before merge |

## 9. Changes since the held-out comparison

*Historical: changes made before V3, plus one December 2026 dependency update. The current results are at the top of this
page.*

None of these has been re-measured on its own on held-out keys; section 14 measures the current pipeline as a whole. Each
was checked the way section 7 requires.

| Change | In this copy? | How it was checked | Result |
|---|---|---|---|
| Amounts must appear verbatim in the cited text, `numeric-claim-policy.v9` (#1397) | yes | zero-cost stand-in drafts and a filing self-check | instrument gate inconclusive; merged on an owner override, recorded as not a pass |
| Adaptive depth: no claim cap, a soft depth target, writer may cite derived figure lines (#1398) | yes | two pre-registered paid gates on development keys | faithfulness 127 and 126 of 128; tag-rule coverage 86.0% → 91.8%; 0 failed runs. R reported only (Δ −0.25, interval −3.95 to +3.45), because its A/A pass rate at that size was below 80%. First-pass acceptance fell from 6 of 16 to 0 of 16: every report needed its one repair and every report was delivered. Merged on owner overrides, recorded as not a pass |
| The debt limitation names its printed portions, `report-key-metrics.v10` (#1442) | yes | zero-cost replay of 82 stored receipts | the new wording fires in 21; code-only change |
| A claim's section must be a plan section ID, `report-writer-specifics.v15` (#1432 part A) | yes | zero-cost stand-ins could not reproduce the error | merged on an owner override, recorded as not a pass; targets the about 1.2% of runs that failed on invented section IDs |
| A per-share loss printed in parentheses reads as the negative it is, `numeric-claim-policy.v10` (#1432 part B) | yes | pre-registered zero-cost self-check on 61,339 chunks from 498 filings, and a replay of the 16 latest stored first drafts | 0 of 600 seeded errors newly accepted; 710 correctly copied per-share amounts newly accepted (30 hand-checked, all correct); first pass on the replay 0 → 1 of 16 |
| Writer checklist v16: a bare cell of a scale-declared table is never written as an amount, a comparison period is named by the table's own heading, and an uncited limitation holds no count or amount, `report-writer-specifics.v16` (#1432 part B) | yes | one pre-registered paid check, 16 development reports, Haiku 5.5 medium | all bars met: first pass 6 of 16 (v14: 0 of 16); tag-rule coverage per-report mean 95.9% (v14: 91.2%); faithfulness 124 of 128 (96.9%), planted errors 18 of 20 caught (at the 90% floor); first-draft flagged items 44 → 11; repairs 10 of 16 reports (v14: 16 of 16). 6 of 16 ties base main's earlier 6 of 16 rather than beating it |
| Dependency security update: LiteLLM 1.101.3 (#1623) and opentelemetry-api 1.45.2 (#1447) | yes | the offline suite and CI | patches the advisories reported against the previous lock file; effect on report output not measured |

Writer v16 brought first-pass acceptance back to 6 of 16, level with the result before the depth change, not above
it. It is one development check on 16 reports, so it is directional; it is not a held-out evaluation, and the
held-out comparison in section 5 remains the headline result.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/writer-v16-dark.svg">
  <img src="images/writer-v16-light.svg" width="640" alt="Writer v16 against v14 over 16 development reports each: first draft passes 0 of 16 to 6 of 16, repairs 16 of 16 to 10 of 16, tag-rule coverage 91.2% to 95.9%, claims supported 126 of 128 to 124 of 128. Directional, not held-out.">
</picture>

The chart compares v16 with v14 (#1398 gate 2) on the same 16 development plans. Its bars are the pre-registered
ones: tag-rule coverage at least 83.7% and at least 95% of sampled claims supported; v14 caught 20 of 20 planted
errors. Coverage here is the per-report mean (v14 91.2%); the #1398 row above gives the pooled rate
(91.8%). The chart shows counts only. The 16 reports are 4 runs for each of 4 development companies, so they are
not independent, and a per-report binomial interval would overstate the precision; claims cluster by report as well.
That is why the result is called directional.

## 10. What is not proven, and what you can reproduce

*Historical: written before V3. For V3, see section 16.7 and the known limits in section 16.10.*

Not proven:

- Faithfulness against human judgment: the judge has no human calibration.
- Generality: the sets are a handful of companies, mostly one model family and one writer configuration.
- Natural errors: planted errors are one-term swaps, which are easier to catch than real mistakes.
- Completeness: recall counts key items stated; a report can still miss something no key lists.
- Usefulness for decisions: not measured and not claimed (see [DISCLAIMER.md](../DISCLAIMER.md)).
- Comparison with other tools or with human analysts: three case studies (section 12) and three unseen companies
  (section 13) against one frontier model and the same model without the harness; no general comparison.
- Report quality: on unseen companies Stock Mates lost to the plain model on completeness, insight, readability and
  numerical accuracy (section 13). Improving it is V3 work: analytical writing, and the end-to-end paid
  experiments planned for it, were deferred there.
- Retrieval beyond the development companies: the keyword fix in section 14 was found and chosen on four
  development companies, and its held-out check rests on 8 questions. Dense-only report retrieval (slightly ahead
  on development data, not significant) and query-dependent keyword weighting are unconfirmed V3 hypotheses, not
  built.
- Dataset exposure: every set's exposure is stated beside its results; the held-out keys and questions are spent
  by section 14, and none remain.

Reproducible from this repository: the offline test suite (`uv run python -m pytest -q -p no:cacheprovider`, no key
and no network), `stockmates verify-receipt` on any report you generate, and the sample report's format and checks.
Not included: the evaluation and scoring tools, the answer keys, the scored reports and the paid-run drivers.

## 11. The sample report check

The [sample report](../examples/sample-report.md) is a demonstration, not an evaluation result. It is one report on
one company, generated on 21 Dec 2026 by code `f3984ccf`, the code after the fixes of section 16.10. The company is a
development case, one of the 12 in section 16.9: it is **not a held-out result and not a benchmark**. The table below
is a **single-company diagnostic on a development case, not benchmark evidence**; the values of record in section 16
are unchanged. The report is unedited CLI output below a short header. It was chosen as the latest report after the
fixes and is shown as generated; its company's earlier report had the second material error of section 16.10, and
the rule added for that error is the one that withholds a sentence here. A step-by-step reading of four of its
items: the [evidence walkthrough](evidence-walkthrough.md).

| Sample (one company, one report) | Result |
|---|---|
| Run | Haiku 5.5, medium effort; local embeddings; the filing set as of 16 Nov 2026 |
| How it was made | a USD 0 continuation of a paid run that a spend guard stopped after its repair call, rebuilt from the stored replies of its 4 paid calls (research, structure, first writer draft, one numeric repair); USD 0.061 for those calls, inside the approved ceiling of the post-fix check and already spent |
| Analysis step | **none**: the continuation could not run it, so the report has no analysis paragraphs; neither view says so, the receipt records it |
| Receipt totals | 7 model calls, 308,739 input and 59,579 output tokens: 3 calls more than the 4 paid calls, one of them the analysis attempt that did not finish, and the other two are not broken down in the receipt events; the 4 paid calls account for 307,938 of the input tokens |
| Receipt | `stockmates verify-receipt`: the full replay matches |
| Figure lines (47) | 0 errors: 35 reported lines equal their filing value, 12 calculated lines recompute from their inputs (12 of 12 recomputed independently, within half a unit of the last stated digit) |
| Narrative amounts (57) | 57 of 57 appear in the cited passage with the same number and scale word |
| Claim screen | 80 entries, 4 of them planted errors (a changed number and a reversed direction in each of two packets): 4 of 4 caught |
| Real claims (76) | 72 supported and faithful; 2 cite only a calculated figure line the reviewer's packet did not hold (both lines recompute); 2 carry a source-label slip (below) |
| Safeguards that fired | 1 sentence withheld by rule N7; 1 limitation repaired (citations added) |

**Who checked what.** Figure lines, narrative amounts and the recompute were checked by code, at no model cost.
Claims against their cited passages were screened by a fresh-context AI reviewer (two Claude Opus
subagents, one packet each, with the planted errors not disclosed to them); they were unmetered and not billed, so the check cost
no API spend.

**The source-label slip.** Two sentences in "Material risks and legal matters" say "the latest quarterly report
states" and cite a passage from the June 2026 quarterly report, while the September 2026 report is in the evidence.
One was judged unsupported and the other partly supported, each by a different reviewer. The September 2026 report does not repeat
these passages, though the transaction they describe is still pending there, so the source attribution is
inaccurate: not a material error (no wrong number, direction, entity or status), but an imprecision a reader can
notice. The bridge loan commitment behind one of the passages ended on 15 September 2026.
The owner kept the sample with one header line on it (21 Dec 2026).

**Wording to note.** One sentence says the share price exceeded the conversion price 'by 130%'. The contract's test is a
price above 130% *of* the conversion price. The quarterly filing also says 'by 130%', and the report repeats it.

**Debt lines to note.** The evidence view labels the filing's convertible notes as total long-term debt and shows its
other long-term borrowings as the noncurrent part, so the two should be added, and the calculated net cash, which
subtracts only the first, is too high by less than 0.1% (not material).

**The withheld sentence.** Rule N7 withheld one sentence that copied a rate from a passage in the notes without the notes'
scale. The sentence also held a correct per-share price, which went with it (section 16.10, K4). The evidence view
counts it ("1 claim(s) withheld by numeric policy"); the readable view does not.

**Limits.** One company, one model, one report, two reviewers of one model family: the table says that this report
passed these checks, not how often a report would. The checks establish that figures equal the filing's tagged values,
that arithmetic matches its inputs, that amounts occur in the cited passage with their scale word and that replay
reproduces the report; they do not establish that a sentence means what the filing means, or that coverage is
complete. A report with no analysis step is less representative of a normal run, which makes one more call for it.
The sample's original receipt and filing files are not distributed, so its replay cannot be repeated from this
repository. The Quickstart replays a synthetic report instead.

## 12. Model comparison: three case studies

**Generated Nov 2026 by an earlier version; not a V3 result.** The nine reports this section scores, and its scores, describe the version that wrote them. The reports are not published.

### Can specialised AI harness engineering close the gap with frontier models?

Across three SEC research case studies, Stock Mates with Haiku 5.5 matched GPT-6.2 Astra on numerical accuracy
(96.7% vs 98.3%) and achieved higher fully supported claim coverage (98.3% vs 88.3%) using about USD 0.052 of Haiku
spend per report. Run as a general agent without the harness, the same Haiku model reached similar accuracy (95.0%)
and slightly lower claim coverage (93.3%) but used about ten times the model spend (an estimated USD 0.55) and 36–49
model calls instead of 3–4 Haiku calls. Here, the harness's clearest contribution is efficiency, predictability and
verifiable citations, with a smaller edge in claim support. Astra and plain Haiku both wrote more complete,
insightful and readable reports, the next targets for harness improvement.

*This was the README headline until V2, in the owner's wording, and is kept here unchanged. Its numerical-accuracy
result did not carry over to three unseen companies (section 13).*

**The question.** Can a lightweight model running inside this harness match a frontier model working alone on the
same filings, and what does the harness add over the same model without it? #1457 (2026-11-24) answers it for
three companies, GOOGL, PFE and META, with one report per system for each. These are case studies: transparent
evidence of what the harness adds, not proof of overall frontier-model equivalence or of lower cost. The nine
reports were scored but are not published; the per-company scores, the prompt and every known defect are in this section
([per-company results](#per-company-results), [the prompt](#the-prompt)).

| | Stock Mates with Claude Haiku 5.5 | Claude Haiku 5.5 without the harness | GPT-6.2 Astra on its own |
|---|---|---|---|
| Harness | this repository's engine: planner, hybrid retrieval, code-printed XBRL figure lines, writer with code checks, sealed receipt | Claude Code, one fresh session per company in a folder holding only the filings file and the prompt; its own system prompt and tools (shell, file read and write), plus the owner's user-level Claude Code settings | ChatGPT (work mode), one new chat per company; its system prompt and tools not controlled |
| Model and effort | Haiku 5.5, planner and writer effort medium; local voyage-4-nano embeddings | Haiku 5.5, effort medium (both confirmed in the session logs) | Astra, reasoning high (owner-reported) |
| Input | the 10-K for fiscal 2025 and the three later 10-Qs, as of 24 Nov 2026 | the same four filings as the same text file Astra received | the same four filings as one attached text file |
| Request | its fixed report request and built-in eight-area coverage policy (the prompt's sections 1 to 8), plus its own Limitations section | [the prompt](#the-prompt), with its file, tool and output lines adapted to a local folder | [the prompt](#the-prompt): nine sections, the same eight plus Limitations |
| Runs | one per company, none failed | one per company, none failed | one per company |

Neither Astra nor the plain Haiku sessions saw a Stock Mates report, prompt internals, answer keys or expected
findings. The session logs show each plain Haiku session read no file other than its filings file (with shell
tools such as grep and sed), its own report and its own tool output, used no web access and wrote only its report. That arm was added after the two-arm results above
were published, and scored with the same scorer and judges; the Stock Mates and Astra numbers did not change.

**Scoring.** One scorer for all three systems, blind to which wrote what, on plain text with citations and labels
removed:

- **Numerical accuracy:** 20 sampled $ figures per report, 60 per arm. Each is located in the filings or their XBRL
  values and judged against the located passages. A figure the report says it calculated, with its inputs shown,
  is scored as a calculation, not as a filing-stated value.
- **Claim support:** 20 sampled claims per report, 60 per arm. A blind Claude Sonnet 5.5 judge checked each against
  the six filing passages a BM25 locator found, and GPT-6.2 Sol cross-checked the verdicts. Then a blind Claude
  Opus 5.5 audit, searching the full filings, re-checked every claim not judged fully supported (see below).
- **Required figures:** per-company checklists of the figures the prompt asks for, valued from the filings' XBRL
  (12, 9 and 13 items, 34 in all).
- **Completeness, insight and readability:** two blind judges, Claude Sonnet 5.5 and Claude Opus 5.5, read both
  reports for a company in shuffled order. For each report they rated the nine sections covered, partly covered
  or missing, and scored insight and readability from 1 to 5 against a written rubric. For the third arm the same
  judges, with the same rubric, read all three reports for a company in shuffled order. That three-way run
  re-scored Stock Mates and Astra within 0.2 points of their published insight and readability means
  (Stock Mates 2.8 and 2.0, Astra 5.0 and 4.2) and again gave Astra 27 of 27 sections; the published two-arm values
  are kept.
- **The third arm's claim figures are its first sample** (owner decision). The plain Haiku reports number their
  headings ("9. Limitations"), which the scorer's Limitations filter missed, so that sample drew 6 of its 60 claims
  from the Limitations sections, which the rule excludes for every other arm. One of those 6 is the arm's only
  unsupported claim. A redraw under the fixed filter, after the first sample had been judged and audited, gave
  46 of 60 (Sonnet), 43 of 60 (Sol) and 58 of 60 (96.7%) audited (19 of 20 for GOOGL, a tie with Stock Mates); it is
  disclosed here and not used. The figure sample is the first one too. The Stock Mates and Astra scoring inputs are
  byte-identical under the fixed scorer.

**Results** (final, after the audit):

| Measure | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Numerical accuracy: sampled $ figures supported, hand-checked (n = 60 per arm) | 58 of 60 (96.7%) | 57 of 60 (95.0%) | 59 of 60 (98.3%) |
| Sampled claims fully supported, audited (n = 60 per arm) | 59 of 60 (98.3%) | 56 of 60 (93.3%); 3 partly, 1 unsupported | 53 of 60 (88.3%); 7 partly, none unsupported |
| Required figures stated | 34 of 34 | 34 of 34 | 34 of 34 |
| Sections fully covered, mean of two judges | 17 of 27 (63.0%) | 27 of 27 (100%) | 27 of 27 (100%) |
| Company-specific insight, 1 to 5 | 3.0 | 3.8 | 5.0 |
| Readability, 1 to 5 | 2.0 | 3.7 | 4.3 |
| Model spend per report, list price | USD 0.052 (mean; USD 0.045 to 0.058), billed API calls | about USD 0.55 (mean; USD 0.45 to 0.67), API-equivalent estimate | not available (see run metrics) |
| Wall time per report, request to final report | 4 min 53 s to 5 min 25 s | 4 min 23 s to 5 min 39 s | not available (see run metrics) |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/case-study-scores-dark.svg">
  <img src="images/case-study-scores-light.svg" width="400" alt="Three case studies, Stock Mates with Haiku 5.5, then Haiku 5.5 without the harness, then GPT-6.2 Astra: numerical accuracy on sampled figures, hand-checked, 96.7%, 95.0%, 98.3%; audited claims fully supported 98.3%, 93.3%, 88.3%, n = 60 per arm; sections fully covered 63.0%, 100%, 100%; insight 3.0, 3.8, 5.0 and readability 2.0, 3.7, 4.3 on a 1 to 5 judge scale.">
</picture>

Stock Mates' section count is the mean of Sonnet's 14 of 27 and Opus's 20 of 27; Astra and the plain Haiku reports
got 27 of 27 from both judges. Both judges scored insight 3 for every Stock Mates report and 5 for every Astra
report; the plain Haiku reports got 4, 3, 4 (Sonnet) and 4, 4, 4 (Opus) for GOOGL, PFE and META. Readability is
the mean of the six ratings per arm. Both judges preferred Astra on insight and on readability for every company,
in both runs.

**How an evaluation bias was found and corrected.** The first claim-support result looked lopsided.

- Sonnet, judging against located passages, supported 57 of 60 Stock Mates claims and 36 of 60 Astra claims
  (95.0% against 60.0%).
- Sol, judging the same passages, gave 50 of 60 against 39 of 60 (83.3% against 65.0%). It agreed with Sonnet on
  183 of 207 verdicts (κ 0.62), yet put the gap at 18.3 points instead of 35.0.
- The likely cause was the locator. It had been calibrated only on Stock Mates claims: 128 of 128 found their own
  cited passage among the top six. Those claims state one fact from one passage. Astra writes sentences that join
  facts from several places, so the top six passages often held only part of the support.
- A blind Opus audit therefore searched the full filings for all 27 claims not judged fully supported (24 Astra,
  3 Stock Mates), with 18 supported claims mixed in as controls. All 18 controls held.
  - Astra: 17 supported, 7 partly supported, none unsupported.
  - Stock Mates: 2 supported, 1 a real error (a share-count change stated in the wrong direction).
- The audited row is the result. The gap fell from 35.0 points to 10.0.
- The plain Haiku reports went through the same steps. Sonnet supported 47 of 60 claims (78.3%) and Sol 42 of 60
  (70.0%); Sol agreed with Sonnet on 98 of 106 verdicts (κ 0.75). The Opus audit re-checked all 13 claims not
  judged fully supported, with 9 supported controls, all of which held: 9 supported, 3 partly supported (total
  backlog put under one segment, a stated expectation turned into "will", and a cost rise attributed mainly to
  legal costs) and 1 unsupported (a Limitations claim that a sentence is cut off and two tables are missing from
  the filings, which the audit found present). The audited result is 56 of 60.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/case-study-claim-audit-dark.svg">
  <img src="images/case-study-claim-audit-light.svg" width="400" alt="Claims fully supported, Stock Mates, then Haiku 5.5 without the harness, then Astra: Sonnet judge on located passages 95.0%, 78.3%, 60.0%; Sol cross-check 83.3%, 70.0%, 65.0%; Opus full-filing audit, the final result, 98.3%, 93.3%, 88.3%. The gap to Astra fell from 35.0 to 10.0 points once the locator bias was corrected.">
</picture>

**Hand-check correction (numerical accuracy).** The scorer marked one correct calculation per arm unsupported; a
hand check corrected both, raising Stock Mates from 57 of 60 (95.0%) to 58 of 60 (96.7%) and Astra from 58 of 60
(96.7%) to 59 of 60 (98.3%). The two items:

- Astra's META standalone September-quarter operating cash flow, calculated correctly from two filings'
  year-to-date values with its inputs shown; the scorer looks for a figure's inputs within one filing.
- Stock Mates' PFE net-debt line, right from the XBRL values; its cash input was not among the passages the judge
  saw.

The plain Haiku arm had three figure misses, none of them a calculation, so the same rule left it at 57 of 60
(95.0%). All three print values the filings state (an acquisition price, Other Bets revenue for nine months, and the
current portion of long-term debt with its maturity); the judge marked each partly supported over another detail.
All three numerical-accuracy figures are lower bounds.

**What it shows.**

- **Where the harness pays off:** with code-printed XBRL figures, retrieval and code checks, a lightweight model
  matched the frontier model on numbers and had more of its claims fully supported, for about USD 0.052 of Haiku
  model spend per report.
- **What the harness adds over the same model:** run without it, in a general coding agent that read the whole
  filings file with shell tools, Haiku 5.5 reached comparable numerical accuracy (95.0% against 96.7%) and slightly
  lower claim support (93.3% against 98.3%), covered all nine sections, and scored higher than Stock Mates on insight (3.8
  against 3.0) and readability (3.7 against 2.0). On these three companies the clear differences in the harness's
  favour are estimated model spend, about a tenth, far fewer model calls (3 to 4 Haiku calls against 36 to 49),
  and properties these scores do not measure: a sealed receipt whose passage and figure citations are checked when
  the report opens. On sections, insight and
  readability the harness scored below the same model, which makes the follow-up work below more pressing.
- **Where Astra is clearly stronger:** analysis, readability and completeness. Its reports connect facts into an
  argument, read as prose and cover all nine sections.
- **The Stock Mates gaps are real product gaps,** listed per report in [per-company results](#per-company-results) and
  planned as follow-up work (#1458):
  - summaries that list facts instead of summarising;
  - a required area that dropped out (META's competitive position);
  - thin legal coverage when the evidence pool misses the filing notes (PFE);
  - a figure-line wording the writer paraphrased backwards;
  - a limitation that contradicts the report;
  - a digest leaking into the highlights table;
  - doubled punctuation.

**Spend.**

- **Generation:** Haiku 5.5 model spend at list price was USD 0.155 for the three Stock Mates reports.
- **Plain Haiku, estimated:** the three sessions ran on a Claude subscription. Their logs record 124 model calls
  and about 18.0 million input tokens, almost all of them cache reads of the growing conversation, most of it above
  the 100,000-token price step, plus 188,050 output tokens. At Haiku 5.5 list price that is about USD 0.53, 0.45
  and 0.67 per report: per million tokens, USD 0.10 input, 0.20 for the one-hour cache writes these sessions made,
  0.01 cache reads and 0.50 output, all five times higher for a call whose prompt is above 100,000 tokens.
- **Evaluation, separate:** the Sol cross-checks cost USD 1.27 for the first two arms and USD 0.98 for the plain
  Haiku arm, including the extra requests of its redrawn sample. The Claude judges and the Astra runs used
  subscriptions and were not metered; their cost is not available, not zero.
- **Not part of these results:** an earlier, larger design (eight companies, repeated runs) was stopped before any
  Astra run, and its Stock Mates spend is excluded.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/case-study-spend-dark.svg">
  <img src="images/case-study-spend-light.svg" width="400" alt="Haiku 5.5 spend per report at list price. Stock Mates, billed API calls: GOOGL USD 0.052, PFE USD 0.045, META USD 0.058; mean USD 0.052. Haiku 5.5 without the harness, estimated from session logs: USD 0.53, 0.45 and 0.67; mean USD 0.55. Astra's cost is not available from its ChatGPT records (subscription), and is not zero. The Sol cross-checks, an evaluation cost, were USD 1.27 and USD 0.98.">
</picture>

**Run metrics.** How each report was produced, with one definition per row across the three systems. Every value
is labelled: *measured* (read directly from a run record), *calculated* (arithmetic on measured values: sums,
differences, or provider-reported tokens times the published list price), *estimated* (calculated with a pricing
assumption that did not apply to the run), *owner-supplied* (retrieved by the owner from ChatGPT's own session
records, not re-checkable here) or *not available*. Times are truncated to the whole second.

| Per report (GOOGL / PFE / META) | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Model, effort and environment | Haiku 5.5, medium, plus local voyage-4-nano embeddings, in this repository's engine; measured (run journals) | Haiku 5.5, medium, in Claude Code; measured (session logs) | GPT-6.2 Astra, reasoning high, owner-reported (the records expose no model ID or effort), in ChatGPT Work Mode with a hosted workspace and a Bash shell; owner-supplied |
| Wall time, request submitted to final report delivered | 4 min 53 s / 5 min 13 s / 5 min 25 s; measured (the driver's job time, launch to finish) | 4 min 41 s / 4 min 23 s / 5 min 39 s; calculated (prompt message to last model message in the session log) | not available: no submission or completion timestamp (see the intervals below) |
| Model calls, including repairs and subagents | 4 / 3 / 4 Haiku calls, plus 2 local embedding calls each; measured (journals) | 39 / 36 / 49 Haiku calls; measured (session logs) | not available; no subagent calls visible (owner-supplied) |
| Top-level tool calls by the model (a batched call counts once) | not applicable: its model calls use no tools; retrieval, figure lines and checks run as code between them | 59 / 43 / 65; measured (session logs) | 24 (21 to the in-chat report, 3 to deliver the file) / 14 / 13; owner-supplied |
| Haiku input and output tokens | 309,157 and 42,838 / 222,621 and 45,519 / 295,002 and 56,134; calculated (sums of provider-reported usage). The local embeddings add 568, 468 and 666 input tokens at no cost | 5,674,464 and 59,394 / 4,688,388 and 54,993 / 7,646,281 and 73,663; calculated (sums of logged usage); input is mostly cache reads of the growing conversation | not available |
| Model cost at list price | USD 0.052 / 0.045 / 0.058; calculated: billed API calls, provider-reported tokens times list price (not reconciled to an invoice) | about USD 0.53 / 0.45 / 0.67; estimated API-equivalent: logged tokens at list price, though the run was not billed per token (Claude subscription) | not available: ChatGPT Plus subscription (owner-supplied), no per-run usage or cost exposed. Not zero, and not estimated from report length |
| Repairs and retries | one writer numeric repair for GOOGL and META, none for PFE; no throttle retries; measured | 0 / 0 / 1 failed tool call, retried; measured | GOOGL: one missing-input recovery and one file-delivery recovery; PFE: one tool call corrected; META: one citation corrected before saving. Backend retries not visible; owner-supplied |
| Manual intervention | none; measured | none: one prompt, no further input; measured | GOOGL: yes, the owner attached the filings after the prompt and asked again for the file; PFE, META: none; owner-supplied |

- **Same boundaries.** Wall time runs from the request to the delivered report for both timed arms, and each arm's
  three runs ran at the same time. Model calls count every request to a model. Tool calls count each top-level tool
  invocation the model made; Stock Mates' model never calls a tool.
- **Astra intervals, not wall times.** File-creation records give two intervals that do not meet the boundary and
  are not compared:
  - GOOGL: 6 min 43 s from the filings upload to the report file, and 13 min 42 s from the prompt upload;
    calculated from owner-supplied timestamps. Both include the owner's follow-up request for the file, and the
    full report had already appeared in the chat.
  - META: about 3 minutes (2 to 4 at minute precision) from the input files' creation to the report file's;
    calculated from owner-supplied timestamps. The final reply came after that.
  - PFE: only the report file's minute is recorded, so no interval exists.
- **The GOOGL run, as recorded.** The filings were attached after the prompt; five tool calls ran before they
  arrived. The scored text is the Markdown file delivered after the follow-up request. Whether it is identical to
  the report shown in the chat is not recorded.
- **How the owner-supplied values were screened.** The owner retrieved them from the three ChatGPT sessions, and
  each value states its method. Values whose method gives no timestamp pair, usage record or billing record are
  marked not available here, whatever the retriever called them. GOOGL's timestamps carry microseconds and UTC;
  PFE's and META's are to the minute, with no time zone stated.
- **Reports as received.** The Astra report headers, written before these records arrived, say cost and
  latency were not measured; the reports were scored as received.

**Limitations.**

- **Sample size:** three companies, one report per arm. No interval and no significance claim; a different
  company or a rerun could change any row.
- **Development exposure:** GOOGL was the demo's sample company until 21 Dec 2026 and was a development test example
  for Stock Mates in earlier work. PFE and META have no known exposure; the owner's own use of the tool was not checked.
- **XBRL advantage:** Stock Mates prints code-checked XBRL figure lines, which neither other arm gets. That helps
  its numbers and required figures, by design.
- **The baseline has a harness too:** Claude Code is a general agent with shell tools, so the plain Haiku arm could
  grep and re-read the whole filings file over 36 to 49 model calls. The owner's user-level Claude Code settings
  load into every session and were part of it. Its cost is an estimate from the logs, not a bill, and the
  arm was added after the first results were known.
- **Uncontrolled harness:** ChatGPT's system prompt and tools were not controlled; the GOOGL run needed the
  filings attached after the prompt and a second request for its file, and it may have read the 0.9 to
  1.7 MB attachment by retrieval rather than in full. Astra's model and effort are owner-reported.
- **Subjective judging:**
  - Sections, insight and readability come from two judges of one model family, using an uncalibrated rubric.
  - The claim and figure scorer was calibrated on Stock Mates outputs before any Astra report existed. The
    locator bias above is the result.
- **Readability format:**
  - The holistic judges read the Stock Mates evidence view as plain text: every claim plus a 61 to 70 line figure
    list. That is not the readable view a person opens, with its business snapshot and 9- to 12-row highlights table.
    The plain Haiku and Astra reports were read as the prose they were written in.
  - The readability scores are published as measured, so Stock Mates' 2.0 is probably an understatement, and its
    gap to the plain Haiku arm on readability is partly a format effect.
  - A matched-format readability evaluation is future work. Section coverage and insight do not rest on the
    format: the thin summaries, the missing section and the generic legal section are in the readable view too.
- **No cost or latency comparison with Astra:** its model calls, tokens, wall time and cost are not available from
  its ChatGPT records; its tool calls and interventions are owner-supplied. Plain Haiku's cost is an API-equivalent
  estimate, because it ran on a subscription.
- **Checklist ceiling:** the required-figures checklist covers only XBRL-tagged items, and all three arms hit its
  ceiling.

### Per-company results

The scores behind the totals above, per company. The plain Haiku scores for sections, insight and readability come
from the three-way run of the same judges (see Scoring above); the Stock Mates and Astra scores are the two-way ones.
Run-metric definitions and labels are under Run metrics above.

#### GOOGL

**Development exposure.** This company was the demo's sample company until 21 Dec 2026 and was a development test
example for Stock Mates in earlier work, so the engine was not new to it. The other two case-study companies have no known
development exposure.

| GOOGL | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Sampled figures supported by the filings (hand-checked) | 19 of 20 (1 partly) | 18 of 20 (2 partly) | 20 of 20 |
| Sampled claims fully supported (audited) | 19 of 20 | 18 of 20 (1 partly, 1 unsupported) | 16 of 20 (4 partly) |
| Sections fully covered, of 9 (Sonnet judge / Opus judge) | 6 / 7 | 9 / 9 | 9 / 9 |
| Company-specific insight, 1 to 5 (Sonnet / Opus) | 3 / 3 | 4 / 4 | 5 / 5 |
| Readability, 1 to 5 (Sonnet / Opus) | 2 / 2 | 4 / 4 | 5 / 4 |
| Generation | 4 Haiku calls plus 2 local embedding calls, no tool calls, USD 0.052 (billed API calls), 4 min 53 s | 39 Haiku calls, 59 tool calls, about USD 0.53 (API-equivalent estimate), 4 min 41 s | 24 tool calls (owner-supplied); the owner attached the filings after the prompt and asked again for the file; model calls, tokens, time and cost not available |

#### PFE

| PFE | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Sampled figures supported by the filings (hand-checked) | 20 of 20 | 20 of 20 | 19 of 20 |
| Sampled claims fully supported (audited) | 20 of 20 | 20 of 20 | 18 of 20 (2 partly) |
| Sections fully covered, of 9 (Sonnet judge / Opus judge) | 4 / 6 | 9 / 9 | 9 / 9 |
| Company-specific insight, 1 to 5 (Sonnet / Opus) | 3 / 3 | 3 / 4 | 5 / 5 |
| Readability, 1 to 5 (Sonnet / Opus) | 2 / 2 | 4 / 3 | 4 / 4 |
| Generation | 3 Haiku calls plus 2 local embedding calls, no tool calls, USD 0.045 (billed API calls), 5 min 13 s | 36 Haiku calls, 43 tool calls, about USD 0.45 (API-equivalent estimate), 4 min 23 s | 14 tool calls (owner-supplied); model calls, tokens, time and cost not available |

#### META

| META | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Sampled figures supported by the filings (hand-checked) | 19 of 20 | 19 of 20 | 20 of 20 |
| Sampled claims fully supported (audited) | 20 of 20 | 18 of 20 (2 partly) | 19 of 20 (1 partly) |
| Sections fully covered, of 9 (Sonnet judge / Opus judge) | 4 / 7 | 9 / 9 | 9 / 9 |
| Company-specific insight, 1 to 5 (Sonnet / Opus) | 3 / 3 | 4 / 4 | 5 / 5 |
| Readability, 1 to 5 (Sonnet / Opus) | 2 / 2 | 3 / 4 | 5 / 4 |
| Generation | 4 Haiku calls plus 2 local embedding calls, no tool calls, USD 0.058 (billed API calls), 5 min 25 s | 49 Haiku calls, 65 tool calls, about USD 0.67 (API-equivalent estimate), 5 min 39 s | 13 tool calls (owner-supplied); model calls, tokens, time and cost not available |

#### GOOGL: known defects (not corrected)

Stock Mates with Haiku 5.5:

- **Reversed direction.** Diluted weighted-average shares rose 1.35% year over year, but the sentence reads as a
  fall. It paraphrases a correct code-printed figure line whose wording, "from" the newer value "and" the older
  one, invites the reversal. The audit marked it unsupported: the one real claim error in the three Stock Mates
  reports.
- **Tag label as metric name.** A figure line calls combined preferred and common dividend payments "ordinary
  dividends", the XBRL tag's label. Judged partly supported.
- **Thin summary.** The business snapshot lists segments, officers and the headquarters instead of summarising
  results, financial position and risks.
- **Misplaced fact.** The credit-facility and commercial-paper sentence sits under "Legal, regulatory and accrued
  matters".

Haiku 5.5 without the harness:

- **Backlog under the wrong segment.** It calls the total revenue backlog the Google Cloud backlog, then says most
  of that total relates to Google Cloud. Judged partly supported.
- **Unsupported label.** It names GFiber as the source of Other Bets' internet-services revenue; the filings do
  not describe GFiber that way. Judged partly supported in the redrawn sample, which is not used for scores.
- **A wrong limitation.** It says the 10-K sentence on the founders' voting power is cut off and that two tables
  are missing. The full-filing audit found the sentence continuing after a page number and both tables present,
  and marked it unsupported. It is a Limitations claim, sampled because of the scorer's numbered-heading bug.
- **Self-declared gap.** It did not analyse the first two 2026 10-Qs separately, so it gives no quarterly trend
  for those periods.
- **Scorer note.** Two figures the scorer judged partly supported, an acquisition price and Other Bets revenue for
  nine months, match the filings. They are not corrected: the hand check covers calculations only.

GPT-6.2 Astra (claims the full-filing audit judged partly supported):

- A sentence gives two quarterly amounts as "they" without naming the measures (operating cash flow and capital
  expenditure).
- A caution about comparing backlog balances across a definition change, which the filings do not give.
- "The principal financial question" framing, written as if it came from the filings.
- A "delay in customer demand" scenario that the filings do not state.

#### PFE: known defects (not corrected)

Stock Mates with Haiku 5.5:

- **Generic legal section.** It names no proceeding and gives no status. A limitation in its evidence view (not
  reproduced here) says the legal disclosures were not in its evidence pool.
- **Thin summary.** The business snapshot is a list of facts (segments, officers, properties, alliances), not a
  summary of results, position and risks.
- **Net-debt line, corrected by hand.** The calculated net-debt line is right from the XBRL values, but its cash
  input was not among the passages the judge saw, so the scorer marked it not supported (19 of 20). A hand check
  corrected it to supported.
- **Scattered outlook.** The outlook statements sit under "Cost programs, savings and later expectations", not in
  a section of their own, and filing-date notes repeat on several lines.

Haiku 5.5 without the harness:

- **Cost lines.** It says restructuring and implementation costs are reported as separate charges. Restructuring
  charges have their own line, but implementation costs sit inside cost of sales, selling and R&D and are broken
  out only in a note. Judged partly supported in the redrawn sample, which is not used for scores.
- **Self-declared gap.** It says it read the risk factors selectively.

GPT-6.2 Astra:

- It calls an HHS 340B pilot program a "drug rebate pilot". The audit judged this partly supported.
- A sentence about evidence expanding the treatable population, which the filings do not state. Partly supported.
- It attributes an acquired-research impairment to a missed survival endpoint, where the filing says
  unfavourable clinical trial results. That figure was judged partly supported.

#### META: known defects (not corrected)

Stock Mates with Haiku 5.5:

- **No competitive-position section.** A required area dropped out. The report says "Requested coverage has gaps",
  and its Coverage section maps 7 of 8 requested areas.
- **Rendering bug.** The Revenue cell of the Financial highlights table prints a raw 64-character digest and a note.
- **Stale limitation.** A limitation says share-repurchase payments were not supplied. The report itself states,
  and a figure line shows, that no shares were repurchased in the nine months; the filing confirms this.
- **Cause misplaced.** A research-and-development sentence ties the headcount decrease to the overall increase
  rather than to employee compensation. Judged partly supported.
- **Thin summary and punctuation.** The business snapshot lists officers and the security chief instead of
  summarising, and some lines carry doubled punctuation before a citation.

Haiku 5.5 without the harness:

- **Stronger certainty.** It says the company "will train" open and closed models, where the 10-K says it expects
  to continue doing so. Judged partly supported.
- **Cause overstated.** It says costs rose mainly because of legal costs. The filing gives legal costs as the main
  driver of general and administrative costs only, and puts infrastructure first for the segment's costs. Judged
  partly supported.
- **Scorer note.** One figure the scorer judged partly supported, the current portion of long-term debt and its
  August 2027 maturity, matches the filings. It is not corrected: the hand check covers calculations only.

GPT-6.2 Astra:

- A risk sentence about infrastructure commitments adds two causes the filings do not state: AI demand
  disappointing and a new generation of equipment. The audit judged it partly supported.
- **Correct calculation, corrected by hand.** Its standalone September-quarter operating cash flow, calculated
  from two filings' year-to-date values with the inputs shown, is arithmetically right. The scorer looks for a
  figure's inputs within one filing, so it marked this one not supported (19 of 20). A hand check corrected it to
  supported.


### The prompt

Astra received this prompt, with `<TICKER>` replaced by the company's ticker. The three prompts differ only in
the ticker. The plain Haiku sessions received the same prompt with four lines adapted to a local folder: the
sources and first "How to work" lines name `filings/<TICKER>.md` instead of an attachment (the latter suggesting
grep, sed or Python as ways to read it), the second also forbids opening any other file, and the last asks for the report to be saved as `reports/<TICKER>.md` as well as given as
the final reply. Stock Mates did not receive it: it ran its fixed report request ("Explain the business and its material
risks using relevant evidence.") with its built-in eight-area coverage policy, which matches the prompt's sections 1
to 8, plus its own Limitations section.

<details>
<summary>The prompt, in full</summary>

```text
You are writing a research report on a US public company for an informed reader who wants to understand the business and its recent filings. Write the whole report yourself.

Company: the issuer with ticker <TICKER>
Date of the report: 24 November 2026 (write as of this date)
Sources: the text of the company's SEC filings, in the attached file `<TICKER>.md`. Each filing starts with a line giving its form, period, filing date and accession number; lines under "### " are the filing's own headings; lines after "[table]" are table rows with cells separated by tabs.

How to work
- The filings are in the attached file `<TICKER>.md`. Read and analyse that file in whatever way you find best; do not change it.
- Use only that file. Do not search the web or use any other source. Do not add facts or figures from your own knowledge.
- Write the complete report in one go. Do not ask questions, offer options or stop part-way.
- Give the complete report as your reply, and also as a downloadable Markdown file named `<TICKER>-astra.md`.

What the report must cover (use these as sections, in this order; you may split a section in two)
1. Research summary: what the business does, its latest reported results, and its financial position or main risks.
2. Business economics: how the company makes money (segments, products, pricing or volume drivers, cost structure).
3. Performance in the periods covered: revenue and net income for the latest reported period with a comparison period; operating income or operating margin; diluted earnings per share; research and development and selling, general and administrative expense where reported; operating cash flow and capital expenditure; share repurchases and dividends paid (or say none are reported); revenue by geographic area, or the segment mix when segments are geographic.
4. Liquidity and capital allocation: cash, cash equivalents and marketable securities; current and long-term debt as filed; sources of liquidity, credit facilities or commercial paper, and the company's own statement on whether its liquidity is adequate.
5. Competitive position: competitors and the company's stated advantages or pressures.
6. Material risks: at least three risks with company-specific substance, not generic categories.
7. Legal and regulatory matters: material proceedings, investigations or contingencies with their current status, or the company's statement that none are material.
8. Outlook as stated by the company: forward-looking statements, plans and expectations attributed to the company; numeric guidance if the company has given any, or say that none is stated; dated events ahead (launches, pending transactions, regulatory decisions).
9. Limitations: what this report could not establish and why.

Rules for every statement
- Use the newest period available for "latest" results, and label every figure with its period (for example "three months ended June 30, 2026" or "fiscal year 2025"). Never call a figure "latest" or "current" unless it is from the newest period you have.
- For every figure, give the value with its unit and scale exactly as reported, and name its source in brackets: the form, the period it covers, and the section or statement, for example [10-Q, quarter ended 2026-06-30, Consolidated Statements of Operations].
- Where the sources cover more than one filing, use them: the newest filing for latest results, and earlier filings for comparisons or history.
- Do not round, estimate, convert or calculate a figure unless you say so and show the inputs.
- If something is not available to you, say so plainly instead of guessing.
- This is informational research only. Give no recommendation, rating, price target or valuation call, and no buy, sell or hold language.

Format and length
- Plain Markdown. Start with a level-1 title, then one level-2 heading per section. Use paragraphs, bullet points and small tables where they help.
- Length: 2,500 to 3,500 words in total, not counting the bracketed sources. Spend the words on substance, not on repeating the instructions.
```

</details>

## 13. V2 report comparison: three unseen companies (#1462)

*Historical: V2, not a V3 result.*

**What this is.** The pre-registered V2 comparison of report quality, published as measured (owner decision D5,
2026-12-07). It is a supplementary result: the V2 milestone itself is the RAG evaluation in section 14, and report
quality moved to the next milestone (V3). Nothing here was re-scored, re-run or tuned after the result.

**Design.**

- **Arms.** **S**: Stock Mates with Claude Haiku 5.5 at medium effort and local voyage-4-nano embeddings, two runs
  per company. **H**: Claude Haiku 5.5 without the harness, in Claude Code, one run per company. **A**: GPT-6.2 Astra
  (reasoning high) through the Codex CLI, with an isolated profile that denies every other user file and the
  network, one run per company. (Section 12's Astra reports came from ChatGPT; these did not.) A Claude Opus 5.5 standalone arm was planned as an extra and
  dropped before any run (owner decision, 2026-12-08): Astra already stands in for a frontier model working alone.
- **Headline set (Set U).** Eight companies were sealed before this round of development and never used for it.
  Three were drawn for this run by a public random draw; the other five stay unseen. They are named here by code
  only: U1, U2 and U8.
- **Regression set.** GOOGL, META and PFE, the section 12 companies, reported apart and never as the headline.
- **Targets (for S only).** P1 substantive coverage ≥ 0.95; P2 company-specific insight ≥ 3.5 and P3 readability
  ≥ 4.0, both 1 to 5; P4 numerical accuracy ≥ 0.97; P5 claims fully supported, audited, ≥ 0.97; P6 model spend per
  report, mean ≤ USD 0.10 and max ≤ USD 0.15; P7 median wall time per report ≤ 6 min.
- **Scoring.** One frozen scorer for every arm, blind to arm, on text with citations and labels removed. P4 and P5
  sample 30 figures and 30 claims per report. A Sonnet 5.5 judge checks support, a blind Opus 5.5 audit (high
  effort) re-checks every claim not judged supported, with supported controls mixed in, and GPT-6.2 Sol
  cross-checks a quarter of the requests. Two judges, Sonnet 5.5 and Opus 5.5, rate P1 to P3 on all three reports
  for a company in shuffled order.
- **Intervals.** With n = 3 companies the interval shown is the range of the company values. No difference is
  called significant.

**Result on Set U** (company mean; S is the mean of its two runs per company):

| Measure (target for S) | S, Stock Mates | H, Haiku 5.5 alone | A, GPT-6.2 Astra | S − H | S − A |
|---|---|---|---|---|---|
| P1 substantive coverage (≥ 0.95) | 0.657 [0.639, 0.667] **not met** | 1.000 | 1.000 | −0.343 | −0.343 |
| P2 insight, 1 to 5 (≥ 3.5) | 2.17 [2.00, 2.25] **not met** | 3.75 [3.50, 4.00] | 5.00 | −1.58 | −2.83 |
| P3 readability, 1 to 5 (≥ 4.0) | 2.00 **not met** | 3.50 | 4.75 [4.50, 5.00] | −1.50 | −2.75 |
| P4 numerical accuracy (≥ 0.97) | 0.750 [0.567, 0.900] **not met** | 0.789 [0.633, 0.867] | 0.911 [0.867, 1.000] | −0.039 [−0.083, +0.033] | −0.161 |
| P5 claims fully supported, audited (≥ 0.97) | 0.972 [0.950, 1.000] **met** | 0.922 [0.900, 0.933] | 0.889 [0.867, 0.900] | +0.050 | +0.083 |
| P6 model spend per report | USD 0.060 mean, 0.078 max, all 12 S reports **met** | not available (estimate not done) | not measured; API-equivalent estimate USD 1.26 to 1.37 | | |
| P7 wall time per report | median 5 min 21 s, max 6 min 26 s, all 12 S reports **met** | 3 min 39 s to 4 min 24 s | 5 min 16 s to 5 min 29 s | | |

**What it shows.**

- **Stock Mates lost to Haiku 5.5 without the harness on P1 to P4,** and to Astra on the same four. On P4 the gap
  to plain Haiku is small and its range includes zero; on P1 to P3 it is large and every company points the same
  way.
- **Stock Mates had the most fully supported claims** (P5) and met its spend and time targets.
- **Section 12 did not carry over.** On three case-study companies Stock Mates matched Astra on numbers; on these
  three unseen companies it did not (0.750 against 0.911).
- **What drives P4.** 26 of the 45 Stock Mates figures not supported on Set U are rounded to one significant figure,
  which the frozen figure check cannot match to a filing. Without them, as a diagnostic and not a P4 value, Stock
  Mates would score 135 of 154 (0.877), still below target. Another check of development reports found most
  unsupported figures in the code-printed highlights table (labels, period wording and calculated rows without
  inputs), not in model-written text; the V2 display change (#1498) relabels them, and it shipped after this run.
- **P1 to P3.** Every Stock Mates report got readability 2 from both judges in every packet. Its reports have 7 to 9
  of the 9 requested headings, but the judges rated about a third of sections not fully answered. Stock Mates
  receives its own one-line report request, not the nine-section brief the other arms received.

**Regression set** (GOOGL, META, PFE; same scorer; the H rows are the section 12 reports, reused unchanged):

| Measure | S | H | A | S − H |
|---|---|---|---|---|
| P1 | 0.694 | 0.954 [0.917, 1.000] | 1.000 | −0.259 |
| P2 | 2.42 [2.00, 2.75] | 3.58 [3.50, 3.75] | 4.83 [4.75, 5.00] | −1.17 |
| P3 | 2.00 | 3.67 [3.50, 3.75] | 4.33 [4.00, 4.50] | −1.67 |
| P4 | 0.883 [0.800, 0.933] | 0.889 [0.833, 0.967] | 0.956 [0.933, 0.967] | −0.006 [−0.167, +0.100] |
| P5 | 0.983 [0.950, 1.000] | 0.933 [0.833, 1.000] | 0.911 [0.867, 0.967] | +0.050 |

A "no regression" rule against the V1 case-study values was met for P5 (0.983 against a 0.963 bar) and **not met
for P4** (0.883 against 0.947). The V1 figures were partly hand-checked and partly from code-printed lines the
scorer now sees differently, so the two are not like for like; the miss is recorded, not explained away.

**Judge checks.** 1,095 support requests; every judge packet returned valid output, two after one re-send (one
support packet and one holistic packet whose first reply was malformed). The two
holistic judges agreed on 313 of 324 section ratings (κ 0.83). The audit's 72 supported controls all held. Sol
agreed with Sonnet on 86% of the items it saw (κ 0.61) and was stricter, most of all on Stock Mates items (κ 0.36
there); Sol changes no score.

**Runs and spend.** All 12 Stock Mates runs completed on the first attempt, with 6 to 8 model calls each and no
prompt above the 100,000-token price step. Astra needed one re-run (a ChatGPT usage limit, disclosed) and plain
Haiku none. Metered spend was USD 0.76 for Stock Mates generation, including a smoke test, and USD 1.67 for the Sol cross-check; the Claude
judges ran on a subscription and were not metered. Two items planned for this record were not done: an
API-equivalent cost estimate for the plain Haiku arm, and a re-check of the price tables on the run date. They are
published as not done.

**Contamination and blindness.** A scan for the three Set U companies across every development folder, database
and the Git history, run before scoring, found them only in allowed places; one run-input manifest outside the
literal allowed list was ruled a run output and accepted as clean by the owner, as were two other working sessions
that mentioned the run folder without opening any file in it. No company or system name leaked into any judge
packet.

### 13.1 How V2 got here: the criteria ledger

Every planned check that was changed, narrowed or skipped on the way to this result, with who decided. Numbers are
private tracker references.

| # | What was planned | What happened | Decided by | Consequence |
|---|---|---|---|---|
| L1 | Measure readability on matched formats during development (#1458) | Moved to this comparison | owner | Readability never measured in development; 2.0 in V1 and in V2 |
| L2 | Keep the smaller evidence budget the pre-registration recommended (#1465) | The larger budget was adopted provisionally | owner override | Pool recall −5 items, beyond the 4-item allowance; P1 to P7 not measured at that point |
| L3 | A blind, paired check of the readable view on 12 development companies (#1465) | Replaced by pool evidence plus this comparison | owner | The only planned product-quality check before the held-out run did not happen |
| L4 | No regression in judged recall and figure reach for the evidence-selection change (#1465, #1481) | Not passed (figure reach −1 per report); merged without it | owner | Figure-coverage risk carried into V2 |
| L5 | An end-to-end comparison including final-report recall (#1481) | Narrowed to the evidence pool; the second stage never ran | owner | The change's effect on report coverage is unmeasured |
| L6 | Two extra key-fact and figure-pick lines in the same change (#1481) | Adopted with both lines missed | owner override | 7 fewer text key facts and 9 fewer figure picks in the pool; the concentration line rose by 9 |
| L7 | Insight and support acceptance for a writer change (#1479) | Changed three times, then stopped; nothing built | owner | No writer improvement; the P2 and P3 gap unaddressed |
| L8 | Two defect classes measured on the adopted design (#1479) | Kept as a record only (1 of 79; 5 of 27; scan recall unmeasured) | owner | Older-quarter highlights recurred in V2 (2 of 12 reports) |
| L9 | A frozen-judge insight bar and a blind pairwise read (#1490) | Replaced by an item-level review | owner | Value no longer measured on the V2 rubric |
| L10 | A guard and a deciding value line for an analysis change (#1490) | Owner judged 6 misses; value exception granted | owner | The value line failed; merged on the exception |
| L11 | A confirmation run with value lines on development keys (#1490) | Correctness only, on 6 development reports; value not gated | owner | Merged with no demonstrated insight gain; the V2 judges rated its lines noise |
| L12 | +5 points of key-finding recall for a highlights change (#1476) | +3.7 points accepted | owner | Component result only |
| L13 | Key-finding recall as a diagnostic of this comparison | Not computed in this record | open | Disclosed below |
| L14 | Disclose L6 in the V2 write-up | — | open | Disclosed below |
| L15 | Disclose that #1490's evidence was development-only | — | open | Disclosed below |
| L16 | P5 at 0.97 during tuning (#1497) | Tuning screens at 0.95 | owner | The full target applies only to final runs |
| L17 | P4 at 0.97 during tuning (#1497) | Tuning screens at "no worse than the base" | owner | The full target applies only to final runs |
| L18 | Read regression-set reports only from the sealed run folder (#1497) | Read-only copies of the six report folders, each file checked against the seal (0 of 1,170 refused) | owner | Set U seal unchanged |
| L19 | A third-judge adjudication of the regression-set judge disagreements (#1497) | Skipped: the cross-check replies sit only in the sealed scoring folder | handoff rule (skip with a stated reason) | Judge agreement there unmeasured |
| L20 | A scorecard over two runs for every development milestone (#1497) | One run for the last milestone; one early run missing P1 to P3 | data limits | That milestone's noise band is the one-run band |
| L21 | A rule: P1 +0.10 and P3 +0.5 from rendering figures as statement tables, or trim the display change (#1497, #1498) | Not met (P1 +0.083, P3 −0.083); the display change was trimmed as the rule says | rule written before the data | Full section ratings rose, but P1 and P3 targets unmet |
| L22 | A staged route to publication with a P1 to P7 readiness gate before any sealed read (#1374) | V2 became this comparison as is, the RAG evaluation (section 14) and these docs; report quality moved to V3 | owner (D1, D5, D6) | P1 to P3 published as measured, well below the plain-model arm |
| L23 | The held-out keys reserved for key-finding recall plus the V2 report-quality judges (#1501) | Spent by the RAG evaluation with judges narrowed to P4 and P5 on Stock Mates reports only | owner | P1 to P3 not measured on those keys; no held-out keys remain |
| L24 | A freeze on display rules until the readiness gate (#1498) | The display change was exempted for labels, periods, calculation inputs and the geography label; the freshness item moved to V3 | owner | Guarded by a P4/P5 check on re-rendered development reports |
| L25 | Pass or fail bars gating each RAG acceptance line (#1501) | Every line is reported against stated reference values; only validity conditions must hold | owner | Results published as measured, with development rows and the keyword baseline |
| L26 | Label a partial geography row with the filing's own segment label (#1498) | The readable view uses a fixed phrase, "Other non-US areas", only when the row provably covers part of non-US revenue | owner | The filing's own caption is not shown |

### 13.2 Disclosures owed by the ledger

- **L13, key-finding recall.** The pre-registration listed key-finding recall as a diagnostic. It is not in this
  record: Set U has no answer keys. Section 14 measures key-finding recall on the held-out keys instead.
- **L14, the evidence-selection change.** The evidence pool used in V2 (#1481) was adopted although, on development
  data, it missed two of its stated lines: 7 fewer text key facts and 9 fewer figure picks reached the pool. It was
  taken for a gain of 9 on the concentration line.
- **L15, development-only evidence.** The V2 analysis change (#1490) was decided on development evidence only, and
  its regression issuers were its development issuers: the regression set above is not independent of it.

## 14. V2 RAG evaluation: retrieval first (#1501)

*Historical: V2, not a V3 result.*

**Naming correction, 2026-12-18.** Where this section says "recall@5" or "recall@10" for a question it means Hit@k:
any gold passage in the top k. Each of those questions has one gold item, so the two are equal. Section 16.4 uses Hit@k.

**The question.** Does the retrieval stage find the evidence a question or a report needs, and does generation then
cite it correctly? Retrieval is measured first and on its own, because nothing downstream can state what retrieval
never found. Generation is measured second, with structural citation checks kept apart from judged correctness.
The design is pre-registered (sample, metrics, reference values and the wording rule for every claim), and no
result gates publication: every line is reported against stated reference values (ledger L25).

### 14.1 Design

**Two retrieval configurations, labelled apart wherever shown.**

- **Setting A, question retrieval** (`stockmates retrieve`): one question is searched over the company's report
  scope, the filings a report is allowed to use. It fuses a keyword ranking (one BM25 query over every substantive
  question word) and a dense ranking (one embedded query, cosine similarity) by equal-weight reciprocal rank fusion (k = 60),
  and keeps the top 10. No chat-model call (the question is embedded once with the configured embedding model).
- **Setting B, report retrieval** (the report graph's `retrieve` node): the planner writes 6 to 13 topics per
  report, and each topic is searched over the whole filing window with the original keyword arm (query variants)
  and dense ranking, fused the same way. Section 14.2 explains why the two keyword arms differ.

**Metrics.** Setting A: recall@5 and @10 (any gold passage in the top k), sufficiency (the passages a full answer
needs), MRR@10 and the first gold rank, for the fused ranking and, from the same call, for each arm alone and for
the original fused ranking as a baseline. Setting B: the funnel of key items from filing window to eligible,
retrieved, admitted to the evidence pool, cited and stated, with the stage that lost each one, and key-finding
recall per report. Generation: **citation resolution** (every report opens and every `P#` and `F#` citation
resolves, which is structural and says nothing about meaning) is reported apart from **semantic correctness**
(judged claim support and numerical accuracy, as in section 13, and judged question answering). Spend, wall time
and reliability are reported beside them.

**Sets, with their exposure.**

| Set | What it is | n | Exposure |
|---|---|---|---|
| Development | 4 development keys and their 88-question set | 55 counted setting A questions (56 answerable, 1 not in the key); 4 reports | The retrieval pipeline and the keyword fix were tuned and chosen on these keys. Every development row carries that label |
| Held-out reports | 3 held-out keys, one fresh report each | 3 reports | Frozen 2026-11-20 and never tuned on item by item; their per-key totals were read in #1122 and named as readers for that run's confirmation; their filing layouts are in the zero-cost filing scan corpus, and 39 to 45 earlier reports exist per company; deny-listed since 2026-11-25 |
| Held-out questions | 25 sealed questions on 3 development keys, one fresh report each | 8 setting A questions; 28 answers (each of the 25 questions asked on its own key's report, plus 3 follow-up controls) | The questions were sealed and unread since 2026-11-20; their keys are development keys whose totals were read in three approved runs |

The held-out keys and questions are spent by this evaluation: none remain for later work. Set U (section 13) is not
used here; it has no answer keys.

### 14.2 Retrieval on development questions, and the keyword investigation

Setting A on the 55 development questions (no chat-model call; the rows reproduce exactly from the pinned code):

| Ranking | recall@10 | recall@5 | MRR@10 |
|---|---|---|---|
| Keyword arm, original | 14 | 11 | 0.12 |
| Keyword arm, fixed | 42 | 35 | 0.48 |
| Dense alone | 45 | 40 | 0.54 |
| Hybrid, original keyword arm | 43 | 34 | 0.44 |
| **Hybrid, fixed keyword arm (shipped in `stockmates retrieve`)** | **45** | **40** | **0.58** |

*Development: the pipeline and the keyword fix were tuned or chosen on these keys.*

**The original design.** Question and report retrieval both fused a dense ranking with a keyword ranking. The
keyword arm built up to eight query variants: the first four non-stopword terms joined by AND, the first two, the
first one, plus fixed hint words, and fused them.

**The weakness.** A filler word among the first four ("much", "happened") that a passage lacks empties the main
variants. The keyword arm found a gold passage for 14 of 55 questions, never one that dense missed, and its noise
pushed dense's hits down: the original hybrid was *worse* than dense alone (6 fewer top-5 hits, MRR 0.10 lower).

**The experiment.** Criteria frozen before any score, zero model spend, development data only. Seven rankings came
from one retrieval per question over the same scope: the original keyword arm, dense and the original hybrid; a
fixed keyword arm (the same term rule, every term joined by OR, ranked by BM25) and its fusion with dense using the
unchanged fusion; and, for information only, both with a 55-word filler list. Sanity checks passed first: the three
original rankings reproduced an earlier rehearsal for every question, and fusing the original arms reproduced the
original hybrid on all 55.

**Results.**

- The fixed keyword arm takes recall@10 from 14 to 42 of 55.
- Fused with dense, it **matches dense on recall** (45 at 10, 40 at 5) and ranks the first gold passage higher (MRR
  0.58 against 0.54).
- It holds gold that dense misses for 2 questions at 10 and 3 at 5; the original arm, for none.
- Against dense, the fixed hybrid rescues 1 and displaces 1 at 10, and ranks first gold better on 14 questions and
  worse on 10. Against the original hybrid it ranks gold better on 23 and worse on 4.
- By company: MRR above dense for three of four, below for one (0.58 against 0.62). By question type: level with or
  ahead of dense on exact-term, literal and table questions; dense stays one ahead on narrative and paraphrased
  questions.
- A filler list adds nothing over BM25's own term weighting (within one question), so none is used.

**Why hybrid was kept and fixed, not removed.** Dropping the keyword arm would have been the simpler change, and
the original arm had earned it. But the fixed arm finds passages dense does not, costs no recall in fusion and
ranks gold higher on average, so question retrieval keeps hybrid with the fixed arm. The original arm stays in the
output of `stockmates retrieve --json` as a labelled baseline. The trade-off is a modest, mixed gain for one more
ranking to explain.

**The report path, tested separately.** Reports retrieve through a different stage: the planner's 6 to 13 topics
each rank the whole filing window (145 to 705 passages) and keep their top 10. Real development reports were
replayed exactly with only the keyword arm swapped: 10 current reports were rebuilt passage for passage, evidence
pool included, and 16 older plans were tested at the topic stage. On reports the fixed arm **did not help**:

- about a third of the topics' top-10 passages changed;
- slightly fewer answer-key items reached the writer's evidence pool: 50 of 87, against 52 with the original arm;
- the topic stage reached fewer key items (97 against 107), and it was worse for three of four companies.

Questions are specific; planner topics are often broad and templated ("what drove results, growth and margins").
An any-term keyword query on a broad objective favours passages that repeat common words, and equal-weight fusion
lets them displace good dense results; most of the loss came from the templated topics. Report retrieval is
therefore **unchanged in V2** (owner decision, 2026-12-08). The standalone keyword arm is better than the original
one on report topics too; fused into report retrieval, it is not.

**Negative findings.**

1. The original keyword arm added no evidence on the development questions and cost ranking quality: hybrid as
   first shipped was worse than dense alone.
2. The fixed hybrid does not raise recall over dense (45 = 45 at 10, 40 = 40 at 5). Its gain is rank, modest and
   mixed by company.
3. 8 questions are missed by every ranking: 4 whose gold passage is outside the report scope, which no ranking can
   fix, and 4 quantitative questions inside it.
4. Fused into report retrieval, the fixed arm lost evidence (50 against 52 of 87 in the pool).
5. Dense-only topic retrieval put 56 of 87 key items in the pool, slightly ahead of today's 52 but not significant
   on four tuned companies. It is a V3 hypothesis, as is weighting the keyword arm by how specific the query is.
   Neither is built.
6. These four companies surfaced the defect, so this is diagnosis evidence. Only the pre-registered held-out
   comparison can show whether the question-retrieval fix generalises; section 14.3 gives its result.

### 14.3 Question retrieval on held-out questions

Setting A on the 8 held-out questions that sit inside the report scope (no chat-model call; pooled totals only, no
per-question or per-company detail is published):

| Ranking | recall@10 | recall@5 | MRR@10 | Median first gold rank |
|---|---|---|---|---|
| Keyword arm, original | 2 | 2 | 0.167 | beyond 10 |
| Keyword arm, fixed | 6 | 4 | 0.450 | 4.5 |
| Dense alone | 6 | 5 | 0.516 | 2 |
| Hybrid, original keyword arm | 5 | 5 | 0.385 | 3.5 |
| **Hybrid, fixed keyword arm (shipped)** | **5** | **5** | **0.625** | **1** |

*Held-out questions: sealed and unread from 2026-11-20 until this run; their keys are development keys.*

- **The pre-registered claim.** The rule written before the run allows one sentence if the shipped hybrid is at
  least the original hybrid on recall@10 and recall@5 and its MRR@10 is no more than 0.02 lower: the fix **held on
  unseen questions**. It did (5 = 5 at 10 and at 5; MRR@10 0.625 against 0.385). The rule allows no claim beyond
  "held", so no percentage gain is claimed.
- **The fixed keyword arm alone** found a gold passage in the top 10 for 6 of 8 questions, against 2 of 8 for the
  original arm, in line with the development change (14 to 42 of 55).
- **Dense alone found one more question in the top 10** than the hybrid (6 against 5 of 8), and the hybrid ranked
  the first gold passage higher (MRR@10 0.625 against 0.516). With 8 questions one question moves recall by 12.5
  points, so neither difference is called real. On development questions the two were level on recall (section
  14.2).
- **Sufficiency** (every passage a full answer needs) was not recorded apart from recall on these questions. On
  development questions it equals recall.

### 14.4 Report retrieval: key-finding recall and where items are lost

Setting B, one report per key (3 fresh on the held-out keys; the 4 development reports are reused receipts from the
same generation code) (Claude Haiku 5.5 at medium effort, local voyage-4-nano embeddings), scored by
the deterministic key-item ladder:

| | Development (4 reports) | Held-out keys (3 reports) |
|---|---|---|
| Key items stated, deterministic (R) | 34 of 87 | 33 of 66 |
| Key items stated, judged | 47 of 87 | not built for held-out keys, by design |
| Key figure items reached (F) | 14 of 22 | 8 of 16 |

*Development: the pipeline was tuned on these keys. Held-out keys: see the exposure in section 14.1.*

A report states between two fifths and half of the items its answer key lists. Where the misses happen was
recorded on development reports only:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/v2-key-item-losses-dark.svg">
  <img src="images/v2-key-item-losses-light.svg" width="640" alt="Where the 87 development key items were lost, in pipeline order: 9 not eligible (outside the window or not located), 4 never asked for by the planner, 16 missed by retrieval, 4 retrieved but not admitted to the evidence pool, 1 admitted but left out of the section plan, 1 picked figure with no figure line, 18 in the writer's evidence but not stated; 34 stated. 35 of the 53 misses happen before the writer sees the item. Development only, 4 reports.">
</picture>

- **Most misses happen before the writer.** Of the 53 items not stated, 35 never reached the writer: not eligible
  9 (7 text, 2 figure), planner never asked 4 (2 and 2), retrieval missed 16 (13 and 3), not admitted to the pool
  4, left out of the section plan 1, and a picked figure with no figure line 1. The writer had the other 18 in its
  evidence and did not state them (12 found by a topic's ranking, 6 fetched only by a planner pick from the filing
  inventory).
- **Retrieval is the largest loss before the writer** (16 of 35), which is why it is measured first, and why the report path was
  tested on its own before the keyword fix was considered for it (section 14.2).
- **Pool waste.** 45.6% of the evidence bytes the writer sees are never cited (32.6% of the topic rows).
- **Held-out keys.** Only the totals above were recorded. The stage split would need the item-level held-out audit
  rows, which are never read, so it is not published.

### 14.5 Generation: citation checks, claim support and answers

**Citations resolve (structural).** All 6 fresh reports (3 on held-out keys, 3 for the held-out questions) and all 4 development reports open and pass
`stockmates verify-receipt`: the seal, the schema and every `P#` and `F#` citation check out, and the offline replay
of the deterministic stages matches. This says nothing about meaning.

**Claim support and numerical accuracy (judged).** Scored by the frozen section 13 scorer on the 3 held-out-key
reports, 30 sampled claims and 30 sampled figures per report:

| Line | Development | Held-out keys | Reference | Reading |
|---|---|---|---|---|
| Claims fully supported (P5) | 0.983 | 89 of 90 (0.989); bootstrap 0.967 to 1.0 | 0.97 | interval within the margin; no "at or above" verdict, because not every report reaches 0.97 |
| Figures supported (P4) | 0.925 | 85 of 90 (0.944); bootstrap 0.90 to 1.0 | 0.97 | inconclusive |

**What claim support measures, and what it does not.**

- The judges see each sampled claim with its citations, sources and labels removed. A blind Claude Sonnet 5.5
  judge (medium effort) checks it against the filing passages a BM25 locator finds. Every claim not judged fully
  supported then goes to a blind Claude Opus 5.5 audit (high effort) that searches the full filings, mixed with 3
  supported controls per report. A claim counts if either judge finds it fully supported; partly supported counts
  as not supported. (Section 13 also ran a GPT-6.2 Sol cross-check; this run did not, and it changes no score.)
- So the line says whether **the filings support what the claim says**. It does not say that the claim's own
  citation is the passage that supports it, and it is not a citation accuracy rate. Citation structure is the
  check above; whether a claim's own cited passages support it was measured in section 4 (126 of 128 sampled claims
  at baseline, 124 of 128 after writer v16), on earlier reports, and was not re-measured in V2.
- **Before and after the audit.** For these three reports only the final pooled total was recorded; the count
  before the audit would need the held-out item rows, so it is not published. In the section 13 comparison, the
  audit re-checked the 29 Stock Mates claims the Sonnet judge had not called fully supported and found 22 fully
  supported, 4 partly and 3 unsupported; all 72 supported controls, across the three systems, held.
- **Figures.** 24 of 26 code-printed table figures and 61 of 64 model-written figures are supported (a split set at
  tally time, descriptive only). 3 of 90 figures are rounded more coarsely than the filing check can match; they
  count as not supported.

**Answering a question** (`stockmates ask`, Claude Haiku 5.5, judged by a blind Sonnet 5.5 judge):

| Line | Development | Held-out questions | Reference |
|---|---|---|---|
| Answered, of answerable | 44 of 47 (0.936) | 7 of 8 | — |
| Correct, of those answered | 41 of 44 (0.932) | 5 of 7 (0.714) | — |
| Correct and cited, of answerable | 40 of 47 (0.851) | 5 of 8 (0.625) | — |
| Correct and cited, of those answered | 40 of 44 (0.909) | 5 of 7 (0.714) | 0.85 |
| Wrongly cited | 1 of 47 | 0 of 8 | ≤ 2% |
| Gaps answered as gaps | 37 of 48 (0.771) | 16 of 20 (0.80) | none |
| No answer shown / wrongly refused | 5 / 3 | 3 / 1 | none |

In development the 3 wrongly refused answers are among the 5 with no answer shown. Held-out answers sit below the reference on 8 answerable questions; date, numeric and safety checks held on all 28
held-out answers. Development: 95 scored questions on 4 development keys, against which the answering path was built
and checked. *Correct* means a claim states the key item's fact: code matches the item's wording or figure first, and
otherwise the judge decides from the question, the item and the claims with their cited evidence only (paraphrase
counts; unsure is "not stated"). *Cited* means that claim also cites a passage where the key locates the fact. A
gap question is handled when the answer declines, or when the judge finds no claim asserting the missing fact.

### 14.6 Cost, time and reliability

| Line | Development | Held-out | Reference |
|---|---|---|---|
| Model cost per report, mean / max | USD 0.049 / 0.060 | USD 0.053 / 0.060 (0.057 mean with the failed first attempt) | ≤ 0.10 / ≤ 0.15 |
| Model cost per answer | about USD 0.010, upper bound | about USD 0.010, upper bound | none |
| Wall time per report, median | not recorded (reused reports) | 3 min 41 s (3 min 25 s to 4 min 09 s), 6 reports | ≤ 6 min |
| Time per answer, median | 4.1 s | 3.3 s | none |
| Time per question retrieval, median | 7.9 s, 55 questions | 7.4 s, 8 questions | none |
| Failed jobs after one retry | 0 | 0 (1 failed first attempt, retried) | none |
| Tokens per report, mean | about 297,000 input, 45,000 output (7 reports on development keys) | not read | none |
| Chat-model calls per report | 4, or 5 with a repair (3 of 7); plus 2 local embedding calls | not read | none |
| Opening a saved report | about 0.75 s per fresh process, 0.22 s of it opening, checking and rendering | not measured | ≤ 2 s warm (#1390) |
| Crash and continue | 18 of 18 offline recovery tests | not applicable | none |

- **Cost** is calculated from the recorded tokens at the model profile's list price; no provider bill was read.
  Answer costs are upper bounds: the answer path records no cache counts, so every input token is priced at the
  cache-write rate.
- **Report time** here is from one run of 6 reports. The section 13 runs recorded a median of 5 min 21 s over 12
  reports, measured as whole-job wall time; the two are different runs with different boundaries, and no speed-up
  is claimed.
- **Question retrieval time** is measured around the retrieval call inside the evaluation, on one Apple M6 Mac
  with 32 GB of memory. It covers loading the company's report scope and keyword index from SQLite, opening and
  verifying its LanceDB vector index, embedding the question with a local voyage-4-nano server, both rankings, the
  fusion and the two baseline rankings computed in the same call. It excludes starting the command and opening the
  company's prepared evidence (database and selection). No chat model is called. It needs a company that a first report has already downloaded and indexed, and that report is a paid run.
- **Tokens and calls** are summed from the receipts of the 4 development reports and the 3 reports for the
  held-out questions, which use development keys (no prompt cache reads on the report path). The 3 held-out-key
  receipts were not read for this line.
- **Opening a saved report** was timed on a copy of one development receipt, six fresh Python processes running the
  CLI's open path (import, seal, schema and citation checks, readable render); settings loading and argument
  parsing are not included.
- **Crash and continue** is the offline test file `tests/test_report_langgraph_recovery.py` with fake model
  providers: a child process dies before its first writer request, after the paid planner and section-plan stages; a fresh process continues it, only
  the unfinished stages are dispatched, and the sealed receipt equals an uninterrupted run's. It is a test, not a
  paid measurement; the one paid kill-and-continue check ran on an earlier pipeline (2026-11-07, USD 0.072).
- **Reliability.** 5 of 6 structure plans were accepted first time and 1 after its repair; the writer needed its one
  repair on 2 of 6 reports; no prompt passed the 100,000-token price step.
- **Evaluation spend.** USD 1.661 recorded for this evaluation's paid runs (development answers, held-out reports
  and answers), against a USD 2.50 ceiling; the judges ran on a subscription (16 judge jobs).

### 14.7 What was not reported, and deviations

Every line the pre-registration lists is above, except these:

- **Held-out sufficiency** (setting A): not recorded apart from recall.
- **Context precision** (the share of the top 10 that is relevant): not measured. The rows record each arm's first
  gold rank, not every gold passage in the top 10, and 42 of the 55 development questions have a single gold
  passage, which would cap a gold-passage precision@10 at about 0.13. MRR@10 and first gold rank are the rank
  measures reported.
- **Held-out loss classes and pool waste** (setting B): no pooled totals were recorded, and deriving them would need
  item-level held-out audit rows.
- **Judged key-finding recall on held-out keys:** not built for held-out keys, by design.
- **Stage times per report, and development report time:** not recorded on the reused development reports.
- **Tokens and calls per report, held-out keys:** the receipts were not read; development is in section 14.6.
- **Answers by question stratum on held-out questions:** not published (development: 33 of 39 from the report, 7 of
  8 from the pool).
- **Report quality judges (completeness, insight, readability) on the held-out keys:** not run (ledger L23).
- **The stage-by-stage funnel** (window, eligible, candidate, admitted, cited, stated): recorded on development
  reports with mixed counting rules, so section 14.4 publishes the loss classes, which add up; no held-out funnel
  was recorded.
- **Key-finding recall against the #1122 values:** not shown; the runs differ in code, keys and reports.
- **The development-key audit of the three reports for the held-out questions,** planned as extra development rows:
  not published.
- **The development split of figures into code-printed and model-written:** not available.

Deviations from the pre-registration:

- It asks for per-company values and the company range. These docs publish pooled totals only, the rule for
  held-out data.
- It describes claim support as the share of claims "their citations support". The frozen scorer it names judges
  claims with their citations removed, against located passages and the full filings (section 14.5); the wording
  here follows the scorer.
- Answer costs are upper bounds, as above.

## 15. V2.1: publication evidence

*Historical: V2.1, not a V3 result.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/v21-themes-dark.svg">
  <img src="images/v21-themes-light.svg" width="480" alt="V2.1 in three themes, measured. Capability-aware harness design: 4.5 model calls per report, repairs included, on a fixed ten-node graph with four model stages and at most one repair each (E5, 6 reports); 0 model calls over 100K tokens, observed on 12 E1 reports (Set U and regression), not guaranteed. Evidence-grounded reliability: 177 of 180 sampled claims supported by their own citation (blind judge, no human calibration); 6 of 6 receipts verify offline and open, all 6 reports on the first attempt, and crash and continue shown by 18 offline tests. Measurable efficiency: 348K tokens processed per report, fresh input 302K plus output 46K, no cache reads on the report path; cold evidence preparation 51 to 68 s per company on one machine with local embeddings, replayed retrieval and pool build about 4 to 5 s.">
</picture>

**What this is.** V2.1 adds evidence and documentation to V2; it changes no product code (the head is
**62e56248**, the V2 head). It has three parts, all pre-registered before the results they govern were read: a
zero-cost Stage 1 on existing records, a fresh three-arm run (E5), and this write-up with its claims audit. The E5
companies are named by code only (F1, F2, F3); Set U by code (U1, U2, U8) as in section 13. The regression set is
the section 12 companies, development issuers, so it is never called independent. n = 3 companies per set: nothing
here is called significant. Usage is stated in model calls and tokens (fresh input, cache reads, output, total
processed) and times in seconds; no amounts of money.

### 15.1 Pre-registration

- **Part A** (sha256 `a63b9a90…`, frozen 2026-12-09 before any Stage 1 result was read): the acceptance lines and
  the wording rule below.
- **Part B** (sha256 `4aa73e77…`, frozen and posted 2026-12-09 before the draw): the E5 design, the live line, the
  scorer and every tool, runner and input file (a 54-file freeze manifest).
- **Amendment B1** (owner-approved, before any audit verdict existed): the frozen layout left the filings outside
  the auditors' job folder, so all five audit packets failed twice with no verdict; B1 rebuilt identical packets in
  a job folder that holds the filings.

| ID | Line | Pass rule |
|---|---|---|
| A1 | Claim support vs plain Haiku | S − H ≥ +0.03 pooled, S ≥ H on ≥ 2 of 3 companies, and S ≥ 0.95 pooled |
| A2 | Completeness guard (validity for A1 and A4) | On sections every arm answers fully, ≥ 15 sampled S claims per company and S's support rate ≥ the other arm's; if it fails, a claim-support lead may only be stated "on less complete reports" |
| A3 | Numbers vs plain Haiku | S ≥ H − 0.02 pooled |
| A4 | Claim support vs Astra | S ≥ A − 0.02 pooled |
| A5 | Numbers vs Astra | S ≥ A − 0.05 pooled |
| A6 | Citation faithfulness (S only) | ≥ 0.95 of sampled claims supported by their own citation; 100% structural resolution |
| A7 | Efficiency vs plain Haiku | S ≤ 0.25 × H on model calls including retries, S below H on output tokens and total tokens processed; fresh input always shown beside them |
| A8 | Efficiency vs Astra | reported, no rule and no claim (another model family) |
| A9 | Report retrieval | description only |
| A10 | Reliability | every receipt opens and verifies offline; recovery tests 18 of 18; every failed job disclosed |
| A11 | Build time | measured per stage, no target |

**Wording rule.** A comparative sentence is allowed only when its lines pass, and then only in the rule's words:
"higher grounding than plain Haiku" needs A1, A2 and A3; "fewer model calls, fewer output tokens and fewer total
tokens processed than plain Haiku, with fresh input shown" needs A7; "competitive with Astra on evidence-grounded
research" needs A4 and A5 (and A2, as part B completed the rule); the report-quality sentence is stated whatever the scores. Nothing claims overall
superiority.

### 15.2 Stage 1: usage, build time and report retrieval (zero cost)

No chat-model call left the machine: embeddings were local and SEC was the only network source.

**E1, usage per arm from the section 13 records.** A totals-only script read the Stock Mates receipts and journals,
the plain-Haiku session logs and the Astra rollouts. Per report; Stock Mates is the mean of its two runs. Fresh
input = uncached input plus cache writes; processed = fresh input + cache reads + output. The two local embedding
calls per Stock Mates report are not model calls.

| Set | Arm | Model calls | Fresh input | Cache reads | Output | Processed | Calls over 100K tokens |
|---|---|---|---|---|---|---|---|
| Set U (U1, U2, U8) | Stock Mates | 4.5 | 309K to 331K | 0 | 42.5K to 51.2K | 351K to 381K | 0 |
| | Haiku 5.5 alone | 30 to 35 | 150K to 212K | 2,914K to 3,655K | 49.3K to 64.8K | 3,113K to 3,932K | 15 to 20 |
| | GPT-6.2 Astra | 14 to 19 | 62K to 70K | 608K to 899K | 12.5K to 13.1K | 691K to 974K | 0 |
| Regression (development issuers) | Stock Mates | 4.5 to 5.0 | 313K to 375K | 0 | 55.3K to 62.8K | 375K to 434K | 0 |
| | Haiku 5.5 alone | 36 to 49 | 161K to 217K | 4,527K to 7,448K | 55.0K to 73.7K | 4,743K to 7,720K | 28 to 39 |
| | GPT-6.2 Astra | 13 to 22 | 55K to 67K | 504K to 961K | 12.3K to 13.1K | 571K to 1,041K | 0 |

The Stock Mates report path uses no prompt cache, so its fresh input is 1.5 to 2.3 times plain Haiku's on every
company. All 12 Stock Mates runs completed on the first attempt. One Astra regression attempt hit a usage limit;
it is excluded from the rows and disclosed. One section 13 Astra rollout file was found to be a byte copy of
another company's; the re-verified rollout is used.

**E3, evidence-pool build time.** Four development companies (186 to 1,472 chunks), fresh scratch roots, two cold
repeats each, 16 of 16 runs first attempt, on one Apple M6 machine with local voyage-4-nano embeddings. Cold
preparation (SEC download, parse and chunk into FTS5, financial facts, embedding and the LanceDB build) took 16 s to
162 s by company size, mostly the dense step; retrieval took 1 to 13 s and pool construction at most 1.0 s, replaying
stored planner replies; the recorded planner call has a median latency of 15.3 s. These are preparation runs and
replays, not report completions.

**E4, report retrieval by arm (development, 4 companies, 87 key items).** Replaying the stored planner topics of
the 10 development receipts through five arms:

| Arm | Key items at the topic stage | Key items in the pool |
|---|---|---|
| Keyword only, original arm | 15 | 48 |
| Keyword only, fixed arm (BM25 over any term) | 29 | 51 |
| Dense only | 39 | 56 |
| Hybrid, shipped | 38 | 52 |
| Hybrid with the fixed arm | 30 | 50 |

Against the shipped hybrid, no arm differs at the pool by a sign test (dense only +4 / −0, p = 0.12); at the topic
stage both keyword-only arms lose items (original +0 / −23, fixed +4 / −13). Hybrid does not beat dense alone on report workloads. 40% of the shipped
pool's bytes sat in rows its report never cited (31% to 47% per receipt).

**Probes.** A cold prepare-only run completes and can be timed without any chat-model call; `retrieve` and
`build_pool` can be timed apart from outside by replaying the stored planner reply. So no product change was needed
to measure build time.

### 15.3 E5: three fresh companies

**Design.**
- **Companies.** Three S&P MidCap 400 companies drawn by a public random beacon after the pre-registration was
  posted. Before the draw, a script removed every company in a hash-only denylist covering the answer-key companies,
  the development companies, all eight Set U companies and every issuer with a retained development database, and
  printed only counts and the drawn names; a contamination scan after the draw was clean. The sealed confirmation
  panel of the next milestone is S&P 500, disjoint by index rules; that reliance is disclosed.
- **Arms.** **S**: Stock Mates at 62e56248 with Claude Haiku 5.5 at medium effort and local embeddings, two runs per
  company. **H**: Haiku 5.5 alone in headless Claude Code, one run. **A**: GPT-6.2 Astra (reasoning high) in the
  Codex CLI with the section 13 isolation, one run.
- **Equal inputs.** H and A got one shared brief: the section 13 prompt with Stock Mates' own coverage sentence and
  its eight area labels as headings. Stock Mates has no free-text request; the same sentence is in its planner
  prompt. All three arms read the same filing window (the newest 10-K by a recorded cutoff plus every later 10-Q)
  and the same XBRL company facts.
- **Scoring.** The frozen section 13 scorer, unchanged and blind to arm: claim support (P5) on 30 sampled claims
  per report with the Opus audit of every claim not judged supported and supported controls mixed in; numbers (P4)
  on 30 sampled figures; completeness, insight and readability (P1 to P3) by two judges, the coverage rubric still
  rating the nine section 13 sections; citation faithfulness (A6) on 30 claims per Stock Mates report; pool
  sufficiency (A9) on 20 claims per company that the other arms' reports state with full support.

**Acceptance lines.**

| Line | S | H | A | Result |
|---|---|---|---|---|
| A1 claim support vs H (P5 pooled) | 0.972 | 0.967 | | **FAIL**: +0.006 against +0.03; S ≥ H on 2 of 3 companies |
| A2 completeness guard vs H | 49 claims, 0.980 | 32 claims, 1.000 | | **FAIL**: F2 had 11 S claims in fully answered sections (15 required), and S's rate is below H's |
| A2 completeness guard vs A | 49 claims, 0.980 | | 34 claims, 0.853 | **FAIL**: F2 had 11 S claims |
| A3 numbers vs H (P4 pooled) | 0.950 | 0.911 | | PASS |
| A4 claim support vs A (P5 pooled) | 0.972 | | 0.922 | PASS |
| A5 numbers vs A (P4 pooled) | 0.950 | | 0.911 | PASS |
| A6 citation faithfulness | 177 of 180 (0.983); 6 of 6 receipts resolve | | | PASS |
| A7 efficiency vs H, per report | 4.5 calls; output 45,743; processed 348,117 | 39.7 calls; output 52,935; processed 3,925,490 | | PASS (calls 0.11 times H's) |
| A7 fresh input, shown | 302,374 | 166,657 | | S higher |
| A8 Astra usage, per report | | | 15.7 calls; fresh input 68,957; cache reads 606,251; output 12,340; processed 687,548 | reported only |
| A9 pool sufficiency, of 60 claims | stored pool 42 | dense-only topics 42 | keyword-only topics 40 | description only |
| A10 reliability | 6 of 6 receipts verify offline and open; S 6 of 6 on the first attempt; recovery tests 18 of 18 | | | PASS |

S model calls are the planner and writer calls, repairs included (4 to 5 per report); the receipt's own count (6 to
7) adds the two embedding calls. A9 per company, stored / dense-only / keyword-only: F1 14 / 14 / 13, F2 13 / 14 /
15, F3 15 / 14 / 12; only the topic rankings differ between those pools.

**Report quality (P1 to P3, pooled; S below both other arms on every company for each).** Completeness: S 0.583, H
0.898, A 0.880. Insight (1 to 5): S 2.75, H 4.08, A 4.83. Readability (1 to 5): S 2.33, H 4.00, A 4.58. Support
verdicts over all arms: 453 supported, 46 partly, 28 unsupported (527); the audit re-checked 98 items, of which 36
were supported controls, all confirmed.

**A11, build time (cold, seconds, F1 to F3).** Preparation 51–68 s: dense embedding and indexing 37 to 48, parsing
9 to 13, SEC download 2.4 to 2.5. Report inputs 7 to 10. Replaying the stored planner reply: topic retrieval 2.2 to
2.5, need retrieval 1.8 to 2.2, pool build 0.2 to 0.3, so retrieval and pool build together take about 4–5 s.

**The sentences the wording rule allows, as `criteria.py` emitted them.**
- "higher claim support than Astra on less complete reports" (A4 passes; A2 against Astra fails).
- "fewer model calls, fewer output tokens and fewer total tokens processed than plain Haiku, with fresh input shown"
  (A7 passes; fresh input 302,374 against 166,657).
- "rated less complete, less insightful and less readable than both other arms on every company".

Not stated: any claim-support advantage over plain Haiku (A1 fails), "higher grounding", "competitive with Astra"
(A2 against Astra fails). A3 and A5 pass, but the rule supplies no positive sentence about numbers, and Set U went
the other way (S 0.750, H 0.789, A 0.911).

**Disclosures.**
- Astra's first attempt failed at sign-in for all three companies (an expired token, no model call); after a fresh
  sign-in, one disclosed rerun each succeeded. No Stock Mates run failed, so A7's means contain every run.
- The draw tool's display bound was 3 to 6, not the 12 part B wrote; display only.
- Metered spend for the Stock Mates runs stayed inside the pre-registered ceiling; plain Haiku, Astra and the judges
  ran on subscriptions.
- The section 13 judges, rubric and audit were reused unchanged; there is still no human calibration.
- Sealed and held-out items were not read.

### 15.4 What each component contributes

Status: **measured** (a recorded comparison isolates it), **tested** (offline tests show the property), **design**
(true of the code, with no measured effect), **not tested**, **not supported** (the records go against it).

| Component | What can be said | Evidence | Status |
|---|---|---|---|
| Retrieval decides what the writer can state | Of 53 development key-item misses, 35 happen before the writer; retrieval is the largest single stage (16) | section 14.4 | measured, development |
| Pool size is a binding limit | A larger pool admitted +13.75 key items (90% interval +11.38 to +16.12) but pushed prompts past the long-prompt price step, so it was rejected | section 8 | measured, development |
| Bounded prompts | 0 calls over 100,000 tokens per Stock Mates report on 6 companies; 15 to 39 per plain-Haiku report | E1 (15.2) | measured; observed, not guaranteed |
| Hybrid over dense alone, questions | MRR@10 0.584 against 0.540 on development and 0.625 against 0.516 on 8 held-out questions; recall@10 45 and 45 of 55, 5 and 6 of 8 | section 14 | weak: rank only, n = 8 |
| Hybrid over dense alone, reports | Pool 52 against 56 of 87 (development, not significant); E5 pool sufficiency 42 and 42 of 60 | E4, A9 | not supported |
| Retrieval versus whole filings in context | Never compared inside the same pipeline; plain Haiku reads whole filings but differs in tools, process and request | none | not tested |
| A fixed graph bounds the work | 4.5 model calls per report (E5); 4.5 to 5 on six more companies (E1) | E5, E1 | measured (the property); design (the cause) |
| Durable execution | Continue runs only unfinished nodes, resends no paid call, seals the same receipt | 18 of 18 offline tests; one paid check on an earlier pipeline | tested; not measured on a V2 paid run |
| LangGraph versus a hand-written pipeline | Never compared | none | design |
| Code checks fire and hold | 14 of 15 safeguards refuse in a named test (architecture.md); writer v16 flagged items 44 → 11; 28 of 28 held-out answers passed the number, date and safety checks | architecture.md, sections 9 and 14.5 | tested; not isolated as the cause of any score |
| Citation faithfulness | 177 of 180 sampled claims supported by their own citation | A6 | measured (judge only) |
| Code-printed figures | Not shown to be more accurate than model-written figures; a development check found most unsupported figures in the code-printed highlights table | sections 13 and 14.5 | not supported; no claim |
| The same model with and without the harness | E5: claim support 0.972 against 0.967 (A1 fails); completeness, insight and readability lower on every company. The arms differ in harness, tools and request | E5, section 13 | measured as an arm difference, not attributed to any component |

How to read it: the harness keeps calls per report low and, in the recorded runs, prompts under the price step
(observed, not guaranteed); it records its usage and enforces citation and
number checks that hold under test. Higher claim support than the same model alone was not confirmed on the fresh
set. Which difference between the arms explains the lower completeness, insight and readability is not tested; it
is a V3 question.

### 15.5 Claims audit

Every claim the project might make, against the records.

| Claim | Records | Verdict |
|---|---|---|
| Fewer model calls than plain Haiku | E5 0.11 times; E1 0.09 to 0.15 times on 6 of 6 companies | supported (A7), only within the W2 sentence with fresh input |
| Fewer total tokens processed than plain Haiku | E5 348,117 against 3,925,490; plain Haiku's are mostly cache reads | supported, only with fresh input beside it |
| Fewer output tokens than plain Haiku | E5 45,743 against 52,935; E1 lower on 5 of 6 | supported on E5 (A7), only within the W2 sentence with fresh input |
| Fewer tokens, unqualified | Stock Mates' fresh input is higher on every company (E5 302,374 against 166,657) | contradicted |
| Faster than plain Haiku | Set U: Stock Mates 288 to 386 s, plain Haiku 219 to 265 s per report | contradicted |
| Cheaper than plain Haiku | No measured comparison: plain Haiku ran on a subscription | unsupported |
| Higher claim support than plain Haiku | E5 A1 fails (+0.006); Set U and the case studies were ahead but confounded by completeness | not supported |
| Higher claim support than Astra | E5 A4 passes, A2 fails | only "on less complete reports" |
| Competitive with Astra | A2 against Astra fails | not stated |
| Numbers at least as accurate | E5 passes A3 and A5; Set U went the other way; 0.97 target not met on any set | no comparative sentence |
| Citations faithful to their own source | A6 177 of 180 on V2 reports | supported (judge only) |
| Receipts verify and open | 6 of 6 E5; 6 of 6 held out | supported |
| Reliable completion | E5 6 of 6 first attempt; writer repair 2 of 6 held out, 10 of 16 in development | supported, with the repair rate shown |
| Crash-safe on real runs | 18 of 18 offline tests; one paid check on an earlier pipeline | supported as tested, not as a V2 measurement |
| Hybrid retrieval beats dense | Questions: rank only, n = 8; reports: not supported | weak / not supported |
| The harness lets a small model match a frontier model | Report quality lower on every company in both sets | contradicted |
| Better reports | P1 to P3 lower on every company | contradicted |
| Fewer model calls than earlier versions of the pipeline | 4.13 per report when the unified planner was adopted (section 5), 4.5 now | contradicted; not stated |

### 15.6 Claims ledger

Every README sentence with a number, a comparison or a component contribution, mapped to its record and status.
A sentence with no row was cut, except the two owner-approved rows marked below. Sections are this page's; register rows (E5-, U-, R-, G-, D-, S-, and W for the
three allowed sentences) are the codes of the evidence register kept with the private records.

| README place | Number or comparison | Register row | Record | Status |
|---|---|---|---|---|
| Theme card | 4.5 model calls per report, repairs included; 6 of 6 on the first attempt | E5-1, E5-9 | 15.3, A7 and A10 | measured |
| Theme card; parts table | 0 model calls over 100K tokens on 12 reports (Set U and regression) | U-4 | 15.2, E1 | measured; observed, not guaranteed |
| Theme card; Results | 177 of 180 claims supported by their own citation | E5-7 | 15.3, A6 | measured; judge only |
| Theme card; Results | 6 of 6 receipts verify offline and open | E5-8 | 15.3, A6 and A10 | measured; structural |
| Theme card; parts table; Results | 18 of 18 recovery tests | D-1 | 15.3, A10; 14.6 | tested; fake providers |
| Theme card; comparison table; report usage | 348,117 processed, 302,374 fresh input, 45,743 output per report | E5-2 to E5-4 | 15.3, A7 | measured |
| Theme card | 51–68 s cold preparation; about 4–5 s replayed retrieval and pool build | E5-11 | 15.3, A11 | measured; one machine, local embeddings |
| Architecture | ten nodes, four model stages, one repair each; RRF k = 60; byte budget from the model profile | none (design, Git) | [architecture.md](architecture.md) | design; refusals tested |
| Parts table | 35 of 53 development misses before the writer; retrieval 16 | R-4 | 14.4 | measured, development |
| Parts table | larger pool +13.75 key items (+11.38 to +16.12), rejected on cost | R-6 | 8 | measured, development |
| Parts table | questions MRR@10 0.625 against 0.516, recall 5 against 6 of 8; report pools 52 against 56 of 87 | R-1, R-3 | 14.3; 15.2, E4 | weak; not supported |
| Parts table | whole filings in context, code-printed figures, LangGraph against a hand-written pipeline | none | 15.4, 15.5 | not tested, not supported, design |
| Parts table; Limitations | 14 of 15 safeguards refuse in a named test; untrusted text instructed, not tested | S-1 | [architecture.md](architecture.md#kept-and-tested-at-the-v21-head) | tested |
| Comparison table | claims fully supported 0.972 / 0.967 / 0.922 (E5), 0.972 / 0.922 / 0.889 (Set U), Set U confounded by coverage 0.657 against 1.000 | E5-5, U-1 | 15.3; 13 | measured; no comparison with plain Haiku |
| Comparison table; Limitations | figures 0.950 / 0.911 / 0.911 (E5), 0.750 / 0.789 / 0.911 (Set U); below 0.97 on every set | E5-6, U-2, G-2 | 15.3; 13; 14 | measured; no comparative sentence |
| Comparison table | model calls 4.5 / 39.7 / 15.7 (E5), 4.5 / 30 to 35 / 14 to 19 (Set U) | E5-1, U-3 | 15.3, A7 and A8; 15.2, E1 | measured |
| Efficiency bullet | "fewer model calls, fewer output tokens and fewer total tokens processed than plain Haiku, with fresh input shown"; fresh input higher | W2, E5-4 | 15.3, A7 | measured |
| Claim-support bullet | "higher claim support than Astra on less complete reports"; A1 +0.006 against +0.03; A2 11 claims against 15 | W1, E5-5 | 15.3, A1, A2 and A4 | measured; A1 and A2 failed |
| Report-quality bullet; Limitations | "rated less complete, less insightful and less readable than both other arms on every company" | W3 | 15.3 | measured |
| Results | 89 of 90 claims and 85 of 90 figures supported on held-out keys | G-1, G-2 | 14 | measured |
| Results; roadmap | key items 33 of 66 held out, 34 of 87 development (47 judged) | R-5 | 14 | measured / development; lower bound |
| Results | MRR@10 0.625, recall@10 5 of 8 (dense alone 0.516, 6 of 8) | R-1 | 14.3 | measured; n = 8 |
| Results | answers: development 41 of 44 correct (40 cited); held out 5 of 7, all cited | G-3 | 14.5 | development / measured |
| Roadmap | the V3 targets | none: owner-approved V3 plan, an exception to the cut rule | 13 | approved targets, not results |
| Sample report | 47 figure lines, 0 errors; 76 claims: 72 supported and faithful, 2 cite only a calculated figure that recomputes, 2 carry a source-label slip | none: a single-company diagnostic on a development case, not benchmark evidence | 11 | measured, code and AI reviewers |

### 15.7 Not measured, and deviations

- **RAG versus whole filings, the `analyze` stage, the writer checklist, LangGraph versus a plain pipeline:** not
  measured in V2.1; they are V3 hypotheses with their own pre-registration.
- **Untrusted filing text:** the prompts instruct the model to treat it as data; no test exercises that, so it is
  "instructed", not "tested".
- **Cache reads for plain Haiku on E5** are not in the totals record; they follow from processed minus fresh input
  minus output.
- **Report wall time on E5** is not published; Set U's is in section 13.
- **Amendment B1** was approved after the reports existed and before any audit verdict; it changed only where the
  audit packets were built.
- **Set U and the regression set** are supporting evidence beside E5, as part A requires, never the headline.
- **Calls across versions:** section 5 counts model call sites in code; the version history counts graph model
  nodes. Neither is used to claim fewer calls than earlier versions.

## 16. V3: publication evidence

**Status: Not ready under qs-v1.** qs-v1 is the project's own written quality standard (private strategy document).
Under it V3 misses two targets (number accuracy and core coverage), its citation-faithfulness line is a screen that was
not judged, and its sign-off read was not run. So V3 is also **not** qs-v1's "Experimental release" state;
"experimental engineering portfolio" describes this repository, not a gate result. Tables A and B and
section 16.3 are one development set, **12 companies, no held-out verdict, no pass mark added afterwards**, and each
states its commit. Section 16.4 is a separate test (benchmark questions, its own run and commit), and Table D is
*historical*: each row comes from its own test, version and commit, and rows are never combined. Nothing here says the reports are ready to use.

**qs-v2, dated revision (owner, 19 Dec 2026).** Whether V3 succeeds is now judged on qs-v2, a second written standard
scoped to V3 engineering evaluation, on four pillars: retrieval quality (reported, no target), factual accuracy,
evidence integrity and operational efficiency. Core coverage, readability, insight and preference depend on editorial
judgements of materiality and usefulness, which are V4 work, so qs-v2 does not measure them. qs-v2 was decided after
bench-v1.3 showed the coverage shortfall, so it is never applied to bench-v1.3: bench-v1.3 keeps its qs-v1 status above,
word for word. qs-v2 does not decide whether reports are ready to use. Section 16.9 is the first result under qs-v2 (a
new run, 20 Dec 2026); section 16.10 records what changed after it, as post-fix verification, not a value of record.

Status words: **Measured** (a recorded run), **Estimate** (adjusted after seeing the data), **Screen** (judge not fully
validated), **Backfill** (computed later from stored reports), **Component check** (current code, offline tests).
Records are in the private tracker, so an outside reader cannot open them; each is named with its Issue comment number
or hash so a table can be matched to it by the owner.

### 16.1 Table A: the bench-v1.3 scorecard (`9fb37d53`, 16 Dec 2026)

12 development companies, 2 runs each, 24 reports, no held-out verdict. Record: #1518 comment 7773977511 (result
record sha256 76779bdf, configuration freeze 6f656358). Bounds are one-sided 95% across companies; for completed
reports, an exact binomial bound.

| Area | Line | Value (bound) | Target | Result | Status |
|---|---|---|---|---|---|
| Trust | Claim support | 0.990 (0.982) | ≥ 0.97 | Met | Measured; calibrated judge |
| Trust | Number accuracy | 0.950 (0.876) owner-adjusted; 0.933 (0.910) blind | ≥ 0.97 | **Missed** either way | Estimate, adjusted after seeing the data; the blind checker is not calibrated |
| Trust | Citation faithfulness | 0.953 (0.929), 183 of 192 | ≥ 0.95 | **Screen only, not judged** | Screen: the judge failed its owner audit (2 of 6 disagreed, both stricter than the owner); the owner dismissed 3 flags |
| Evidence | Reports that open and replay | 24 of 24 | all | Met | Measured by code |
| Reliability | Completed, verifiable reports | 24 of 24 (0.883) | ≥ 0.95 on the point value; the bound is reported, not gated | 24 of 24 completed and verifiable, lower bound 0.883, beside a 0.95 target | Measured; 24 runs cannot show 0.95 |
| Efficiency | Cost per report | mean USD 0.054, max 0.081 | ≤ 0.10 mean, ≤ 0.15 max | Met | Measured |
| Efficiency | Time per report | median 3:35, p90 5:21 | median ≤ 6:00 | Met | Measured |
| Efficiency | Tokens per report | median 322,305: input 275,016, output 44,178, cached 0 | none | – | Measured; medians do not add up, and the total includes about 700 local embedding tokens |
| Efficiency | Model calls per report | median 4, range 4 to 6 | none | – | Measured; plus 2 local embedding calls |
| Coverage | Core-item coverage | 0.602 (0.482) | ≥ 0.80 | **Missed** | Measured; judge calibration reused from 14 Dec (40 of 42 known answers; owner audit 2 of 12 against a limit of 3) |
| Quality | Readability, 1 to 5 | 2.29, against 3.85 and 4.65 for the two comparison arms | ambition 4.0 | Not reached | Screen; behind both arms (differences −1.56 and −2.35, underpowered) |
| Quality | Insight, 1 to 5 | 2.79 | ambition 3.5 | Not reached | Screen (diagnostic) |
| Quality | Preference | ranked last in 24 of 24 | none | Last | Screen |

The two comparison arms are the same model without the harness (fresh) and a frontier model on its own (stored, not
generated the same day). Against them the record shows non-inferiority on claim support and number accuracy, no
demonstrated coverage parity (all-items coverage differences of −0.134 and −0.108; core −0.186 and −0.117) and far lower readability. It is not a claim that
Stock Mates is better or cheaper overall.

**Three arms on the same 12 companies (bench-v1.3, company means).** The arms are Stock Mates with Haiku 5.5 (two runs
per company), Haiku 5.5 without the harness (the same model as a general agent in Claude Code with shell and file
tools, given the filings and their XBRL facts, without Stock Mates; fresh) and GPT-6.2 Astra (high reasoning effort, in
Codex over the same files; stored reports from 12 Dec, not generated the same day). All three had the same filings,
cutoff, XBRL facts and report brief. Judges are Claude-family models, with claims audited at high effort. Record: result record sha256 76779bdf, section 3.

| Line | Stock Mates with Haiku 5.5 | Haiku 5.5 without the harness | GPT-6.2 Astra |
|---|---|---|---|
| Claim support (calibrated judge) | 0.990 | 0.947 | 0.922 |
| Figure accuracy, blind (unvalidated) | 0.933 | 0.853 | 0.939 |
| Core-item coverage | 0.602 | 0.788 | 0.719 |
| Readability, 1 to 5 (unvalidated) | 2.29 | 3.85 | 4.65 |
| Insight, 1 to 5 (unvalidated) | 2.79 | 3.96 | 4.85 |
| Cost per report | USD 0.054 | not metered (subscription) | not available (stored report) |
| Time per report, median | 3:35 | 4:21 | not available (stored report) |

"(unvalidated)" marks a line scored by a checker or judge that has not been validated against owner-checked answers; it
is a screen, not a measurement. On claim support and figure accuracy the record shows non-inferiority, not superiority.
For core coverage it shows no demonstrated parity. The readability differences are "not shown, underpowered" in the
record, and are plain in direction. Cost and time for the stored arm are not available, and the subscription arm's cost
was not metered.

**Dated correction, 18 Dec 2026.** The posted bench-v1.3 record calls citation faithfulness "met". That word is
withdrawn: the judge failed its owner audit, so the line stands as a screen only. The number-accuracy line is fragile:
one fewer control error in one company would read 0.971 and 0.934, and of the rounding class (24 of 720) the owner supported 21
after the data were seen.

### 16.2 Table B: evidence flow, an offline backfill of the same 24 reports

Computed on 18 Dec 2026 from the stored reports with `9fb37d53` code and **keys re-anchored after the results were
known** (PR #1575 changed only the passage pointers of 8 of 12 keys: no item, quote or value changed; all 948 recorded
recall verdicts still match). Development set, no pass mark. Record: #1518 comment 7824133727 (result record sha256
8beb19f9; pre-registration 8c7994d2, posted before any result, comment 7823360872). Two runs gave byte-identical
output. It describes `9fb37d53`, not later fixes. Metered spend: none.

| Line | Value | Status |
|---|---|---|
| Pool sufficiency, overall (all located text items; company mean of 12) | 0.653 (eligible-only 0.684) | Backfill |
| Pool sufficiency, core items | 0.689 (eligible-only 0.706) | Backfill |
| Run-to-run spread, mean absolute (max) | 0.032 (0.091) | Backfill |
| Core items not stated, by the stage that first lost them | 153: ranking 52, figure not in the writer's view 36, writer selection 23, cited but not stated 17, admission 13, eligibility 8, admitted but not in view 2, planner never asked 2 | Backfill |
| Text reach, of 776 key item-runs | eligible 734, candidate 555, admitted 492, cited 427 | Backfill |
| Core figures reaching the writer's view (11 companies) | 0.566 | Backfill |
| Evidence utilisation (cited ÷ admitted, text) | 0.868 (427/492) | Backfill |

Footnote, not a comparison: an earlier bench (v1.2, `4d6c6efe`) used different reports, keys and stage labels and
recorded sufficiency 0.683 overall and 0.712 core, and 150 core losses (ranking 49, figure not in view 36, writer
selection 28, cited not stated 17, admission 10, eligibility 8, view cut 2). **No change between versions is claimed.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/v3-evidence-flow-dark.svg">
  <img src="images/v3-evidence-flow-light.svg" width="400" alt="Key items in the pool, cited and stated, bench-v1.3, 24 reports, development set. Text, 776 key item-runs: in the evidence pool 492, cited 427, stated 428, of which 37 stated outside the pool. Figures, 172: in the pool 61, cited 22, stated 62, of which 26 outside the pool. Stated is the recall judge's verdict and can exceed cited; the chart does not say why.">
</picture>

| Group | Key item-runs | In the pool | Cited | Stated | Stated, outside the pool |
|---|---|---|---|---|---|
| Text, all | 776 | 492 | 427 | 428 | 37 |
| Text, core | 274 | 185 | 172 | 173 | 14 |
| Figure, all | 172 | 61 | 22 | 62 | 26 |
| Figure, core | 94 | 41 | 18 | 42 | 14 |

"Cited" is the audit stage; "stated" is the recorded recall verdict. Of the 62 stated figures, 43 were not cited and
26 have an audit stage outside the pool; a figure can reach the writer through the figure lines without a pool stage.
This join does not say why, and nothing here explains the 37 stated text items outside the pool. These are
diagnostics, not gates.

### 16.3 Number-accuracy fixes: a targeted regression check, not an accuracy estimate

**Targeted regression check, not an accuracy estimate.**

Two V3 fixes keep a filing's scale word with an amount: `#1570` (statements) and `#1572` (notes passages). Neither has a
measured effect on the overall number-accuracy rate above (0.950 and 0.933 stand as recorded).

- **`#1570`, paid check at `e4c46bbc`:** 10 reports on 5 companies chosen by role (two because they showed the defect),
  two runs each, no noise reference. In the company with the defect, amounts missing their scale fell from 73 to 2 by
  code count, and to 0 after the owner's review. The code flagged 3 amounts as over-scaled; the owner judged all 3
  correct. All 10 reports opened and replayed. One other company still understated 4 amounts 1,000 times, the class
  `#1572` targets.
- **`#1572`:** inputs only. 64 more passages across 213 filings carry a scale, none lost; a blind agent review rated
  64 of 64 correct. No writer-level run exists.
- **Offline replay, all 24 reports, `9fb37d53` against `2db80abf`** (same record as table B; writer input only, no
  model call):

| Outcome | Amounts |
|---|---|
| Flagged by the code-only scale counter (no owner review of the flags) | 83 amounts in 5 reports of 3 companies |
| Corrected: the cited passage now carries the implied scale | 78 (one company 72 of 73, another 6 of 6) |
| Remaining: the passage is in the pool and still has no scale | 4 (a third company, 0 of 4) |
| Undetermined (no single implied scale) | 1 |
| Regressed (a correct amount gains a wrong scale, a scale is lost or changed, a pool row is displaced, or a writer request passes 97,000 tokens) | 0 |
| Controls the fixes should not touch (4 reports of 2 companies): pool and limit identical | 4 of 4 |
| Exposure reported beside the total: other amounts whose cited passage now carries a scale | 20 |

The largest estimated writer request is 93,539 tokens (limit 97,000); the pool limit is unchanged in 24 of 24 reports
and no pool row was displaced. **Not covered:** the counter is provisional with known false flags; errors the owner
labelled in two other companies are not in its population; the 78 corrections sit in the company the fix was built
for and in one more; and these are counts on the writer's input, so they do not show that the writer states the
scale, and they are not an accuracy rate. Label: *Targeted regression check, not an accuracy estimate*.

### 16.4 V3 benchmark question retrieval (demonstrated capability, diagnostic)

**Status: Measured.** A demonstrated capability and a diagnostic, not a release gate and not a qs-v1 line. 96
development benchmark questions on the 12 development companies, written by a model from AI-drafted keys without a
full owner review; no held-out confirmation. Question path, top 10; run of 22 Dec 2026 at `161ea47f` on indexes built at
`9fb37d53`, benchmark `bench-v1-r3a`, zero cost. Records: #1519 comment 7938189537 (the run, and the first corrected
labels, `bench-v1-r3`) and #1601 (`bench-v1-r3a`, 22 Dec 2026). V3 question search is frozen at `161ea47f`.

Questions retrieve with the benchmark question itself; reports retrieve with planner topics. These results do not measure planner effectiveness.

| Metric | Hybrid, all (96) | Dense, all (96) | BM25, all (96) | Hybrid, in scope (87) | Dense, in scope (87) | BM25, in scope (87) |
|---|---|---|---|---|---|---|
| Hit@5 | 73 | 68 | 66 | 72 | 68 | 65 |
| Hit@10 | 82 | 79 | 71 | 81 | 77 | 70 |
| Recall@5 | 0.724 | 0.661 | 0.641 | 0.793 | 0.730 | 0.701 |
| Recall@10 | 0.818 | 0.786 | 0.698 | 0.897 | 0.856 | 0.764 |
| MRR@10 | 0.633 | 0.611 | 0.566 | 0.692 | 0.671 | 0.619 |
| Complete evidence@10, all-question tally | 75/96 | 72/96 | 63/96 | 75/87 | 72/87 | 63/87 |

**The gain over the earlier 68/96 comes from benchmark corrections, not better retrieval.** The search did not change:
with the old questions and labels, the rerun gave the same ranks and scores as an earlier run on the same indexes, on
all 288 question-and-search pairs. Hybrid, all 96 questions:

| Hybrid metric | Old labels, same indexes | Retrieval change | First corrections (`r3`) | Rewording 8 questions (`r3`) | Second corrections (`r3a`) | Current |
|---|---|---|---|---|---|---|
| Hit@10 | 68 | 0 | +11 | 0 | +3 | 82 |
| Complete evidence@10 | 64 | 0 | +9 | 0 | +2 | 75 |
| MRR@10 | 0.476 | 0 | +0.145 | +0.006 | +0.006 | 0.633 |

History: the first corrected set, `bench-v1-r3`, gave hybrid 79/96, 73/96 and 0.627. `bench-v1-r3a` replaced it as the
V3 benchmark of record the same day (owner decision, 22 Dec 2026). The rise from 73 to 75 is label correction, not
better search.

- **Definitions.** A question has one or more needs (facts it must find), and a label lists the passages accepted for
  each. Hit@k: any accepted passage in the top k. Recall@k: the share of a question's needs found in the top k,
  averaged. MRR@10: 1 over the rank of the first accepted passage, 0 if none is in the top 10. Complete evidence@10:
  every need found in the top 10, or one passage holding the whole answer. A need whose evidence is split across
  passages counts only when every part is found. Hybrid (shipped for questions) is
  reciprocal-rank fusion (k 60) of BM25 any-term and dense; dense uses local embeddings; BM25 is the any-term keyword
  arm alone. The report path still fuses its original keyword arm with dense.
- **Denominators.** All questions, n 96. In scope, n 87: every need has accepted evidence inside the search scope. The
  other 9 each have a need with none, so they cannot be complete and count as incomplete in the 96.
- **Scope limit.** Question search returns passages. It leaves out the primary financial statements, whose figures
  reports carry separately, and some notes. That accounts for 9 of the 21 questions hybrid leaves incomplete.
- **The corrections.** Two rounds. The first (`r3`) corrected labels by reading the filing text, never the retrieval
  rankings, and reworded 8 questions; 14 questions gained Hit@10 and 3 lost it. An AI-assisted SEC verification (via
  ChatGPT, owner adjudicating) checked 36 questions of the label revision before `r3`, not the final wording of the 8.
  The second (`r3a`) followed the same kind of verification of 33 questions and changed the labels of 5. It added 2
  complete questions each for hybrid and dense and took 1 from BM25. Its scoring rules were written after the verdicts
  and the `r3` ranks were known, but before any `r3a` score. Neither verification was unaided human work, and
  together they did not cover all 96 questions.
- **Hybrid's results prompted the second round.** Its 33 questions were all 23 that hybrid left incomplete, 5 with
  rounded passages and 5 drawn at random, so the corrections could favour hybrid. A sweep of all 96 questions for
  missed figures, over all three searches, reduces that risk but does not remove it. The project's own rule is that a
  reference is never revised after reading a method's output. The owner overrode it for this benchmark on 22 Dec 2026,
  because the fixes come from filing text and the review was AI-assisted SEC verification with owner adjudication.
- **Old and corrected scores are not on one scale.** The old labels missed valid copies of the answer on 40 questions,
  and accepting those copies makes a hit easier.
- **Limits.** Development set only (12 companies). Hybrid leads dense by 3 questions on Hit@10 and on complete evidence
  over the 96; no uncertainty was computed, so this does not show that hybrid is better in general. A valid passage
  still missing from a label counts as a miss. Precision@K and nDCG were not measured. The report-path "recall" of the
  first V3 pilot was ruled invalid as a headline and is not published.
- **No retrieval change followed.** Three offline changes to question search were screened on this benchmark the same
  day (structured figures chosen by word matching, deeper fusion, and table captions with duplicate removal). None was
  adopted.

<details>
<summary>History: the 13 Dec 2026 run, superseded (earlier labels and index)</summary>

Run `dbf71fb9`, notes scope v16. Records: #1519 comment 7670869935 (the run), comment 7829329740 (definitions,
denominators and limits, 18 Dec 2026) and comment 7829287016 (the all-question complete-evidence tally). Index label:
pre-15-Dec index. Its MRR@10 is 0.487; the 0.476 above is the old labels, re-anchored, on the later indexes.

| Metric (13 Dec 2026) | Hybrid, all (96) | Dense, all (96) | BM25, all (96) | Hybrid, eligible (76) | Dense, eligible (76) | BM25, eligible (76) |
|---|---|---|---|---|---|---|
| Hit@5 | 62 | 60 | 52 | 62 | 60 | 51 |
| Hit@10 | 68 | 67 | 60 | 67 | 67 | 59 |
| Recall@5 | 0.625 | 0.609 | 0.521 | 0.789 | 0.770 | 0.651 |
| Recall@10 | 0.688 | 0.677 | 0.609 | 0.862 | 0.855 | 0.763 |
| MRR@10 | 0.487 | 0.461 | 0.418 | 0.613 | 0.582 | 0.525 |
| Complete evidence@10, all-question tally | 64/96 | 63/96 | 57/96 | 64/76 | 63/76 | 57/76 |
| Complete evidence@10, two-item questions (as recorded) | 3/10 | 4/10 | 2/10 | 3/8 | 4/8 | 2/8 |

The 76 eligible questions left out 13 whose gold could not be located and 7 out of scope; that set is not comparable
with the 87 above. A miss audit of the 9 eligible hybrid misses found 5 metric false negatives and 4 real misses: the
labels undercounted, which the 22 Dec corrections address.

</details>

**Criteria ledger.** Two pre-set criteria were changed, decided by the owner on 18 Dec 2026 (record: #1519 comment
7829329740). Neither changes a qs-v1 line.

| | Original criterion | Replacement | Effect on qs-v1 |
|---|---|---|---|
| 1 | A V3 retrieval lever built from planner queries phrased as questions, with the loss diagnosis (section 16.8) used to find it | The diagnosis counts the ranking losses only, from stored traces; the build is cut from V3 and deferred to V4; V3 allows at most one build | None: diagnostic or lever only |
| 2 | The strategy's simpler-arm rule, applied to dense-only search on reports (pool sufficiency +0.013 against a 90% lower bound of +0.003; question Hit@10 −0.010 at notes scope v16, 13 Dec labels) | Not acted on; deferred to V4 with dense-only report search | None: diagnostic or lever only |

<details>
<summary>History: the V2 question sets (55 development and 8 held-out questions, <code>c34bfcac</code>)</summary>

| Test | Questions | Shipped hybrid search | Comparison |
|---|---|---|---|
| V2, `c34bfcac`, development | 55, 4 companies | Hit@10 45, Hit@5 40, MRR@10 0.584 | Dense alone 45 / 40 / 0.540. Before the keyword fix 43 / 34 / 0.442 |
| V2, `c34bfcac`, held-out (spent) | 8 | 5 / 5 / 0.625 | Dense alone 6 / 5 / 0.516. Before the fix 5 / 5 / 0.385 |

The tool called Hit@k "recall@k" in the V2 records and section 14; it is Hit@k, because each of those questions has
one gold item. The V2 keys were drafted by AI from filings and owner-reviewed; the 55 questions were used to choose the
keyword fix, and 8 of them use a passage from the product's own pool, so they are not independent of the system. One
held-out question is 12.5 points. These rows are never combined with the V3 table above.

</details>

### 16.5 Table D (historical): components and trade-offs, each from its own test

Version, commit or Issue, and sample differ by row, so no row is compared with another. All are *Measured, historical*
unless the row says otherwise; development means the companies the pipeline was tuned on.

| Choice | Test (version, sample) | Result | Decision |
|---|---|---|---|
| Keyword-search fix, questions | V2, `c34bfcac`: 55 development questions | Keyword hits 14 to 42 of 55 | Shipped for questions |
| The same fix on reports | V2 report path: 10 receipts, 4 keyed (87 key items) | Key items in the pool 52 to 50 of 87 (a different sample from the 16 older plans, where the topic stage fell 107 to 97) | Not used for reports |
| Dense-only search, reports | V3: `5fab34c2`, 21 receipts, 12 companies, all items; and `dbf71fb9`, same receipts, common-eligible items | Pool sufficiency +0.013 (90% lower bound +0.003) and +0.025 (lower bound +0.015) | Not adopted; a V4 question |
| Evidence pool twice as large | V1 era, #1270 (2026-11-20): 56 plans, development key items | +13.75 key items admitted per plan (90% interval +11.38 to +16.12), at about 6 times the cost | Rejected |
| One planner instead of several steps | V1 era, #1122 (2026-11-21): 3 held-out companies, 8 plans each | +4.50 key items per plan (90% interval +2.69 to +6.31); model calls 122 to 99 | Adopted |
| Extra analysis step | #1490: 7 development reports | No demonstrated value | Shipped, disclosed |
| Prompt caching | #1260: paid question-answering run; report cost repriced, not rerun | Questions: cost per question down 82.1%. Reports: down 8.5% (Estimate) | Questions only |
| Lower writer effort | #844: 16 runs against 16 | 5 of 16 failed, against 0 of 16 | Rejected |
| Same model, with and without the workflow | V2.1 E5, `62e56248`: 3 fresh companies | Claim support 0.972 against 0.967; calls 4.5 against 39.7 | Support target missed; **no superiority claim** |

### 16.6 Table E: capability checks (offline tests that ship in this repository)

**Two test suites, not one.** The private source repository's full suite at `2db80abf` was 7,561 passed, 1 skipped;
that is a historical private result and includes tests that are not in this repository. The suite in this repository,
run on the exported tree from a fresh clone with no key and no network, was **6,050 passed, 3 skipped** on 22 Dec 2026
(exported from private commit `81cc9ec2`). The table below names only tests that ship here.

| Capability | Evidence that ships |
|---|---|
| Continues after a killed process | `tests/test_report_langgraph_recovery.py` |
| One planner repair, then fails closed; no client retries (any provider attempt is recorded and reserved) | `tests/test_report_planner.py`, `tests/test_llm_client.py` |
| No default model, no silent fallback | `tests/test_llm_client.py`, `tests/test_report_llm_backend.py` |
| Altered receipts and unresolved citations refuse to open | `tests/test_report_receipt_open.py` |
| Scale-word fixes | section 16.3 |

These are offline tests, not measurements on a paid run.

### 16.7 Method, calibration and what you cannot reproduce

- **Judges.** Claim support and coverage are calibrated judges (coverage after a repair accepted on 14 Dec). Two figure
  checkers and the first citation-faithfulness judge were rejected on calibration; the second faithfulness judge is a
  screen. Judges are Claude-family models; agreement between two models is never treated as human calibration.
- **Number accuracy** has no calibrated automatic checker: the blind checker accepts an amount with or without its
  scale word, so it cannot see the defect the fixes target.
- **Provenance.** Answer keys, scored reports, the records and the evaluation tooling are private and not in this
  repository; the keys were AI-drafted under a fixed method, frozen by hash and owner-reviewed. Eight of the twelve
  keys had their passage pointers repaired after the results were known. The synthetic receipt check in the README is
  the part an outside reader can run.
- **Not run:** the sign-off read; a held-out verdict; a new full baseline; a writer-level measurement of the scale
  fixes; a retrieval or figure build and its paid check (no lever qualified, section 16.8). V3 work after 16 Dec is not in these numbers.
- **Cost.** Metered V3 spend was USD 4.507 of a USD 12 ceiling; the publication work added none.

### 16.8 After the scorecard: a loss diagnosis and no build (a null result)

On 18 Dec 2026 the 153 core losses of section 16.2 were diagnosed from the stored traces of the same 24 reports, at no
cost: no model, judge or embedding call. The pre-set rule: a lever goes forward only if its largest possible gain is at
least +0.03 core text pool sufficiency or +0.10 core figure reach, within today's prompt size. Record: #1519 comment
7830232965. Status: Backfill, except where a line says *inferred* (it rests on a stated assumption).

| Lever (loss stage) | Largest possible gain | Within today's prompt size | Goes forward |
|---|---|---|---|
| Fixed figure lines that do not depend on the planner (figure not in view, 36) | Core figure reach +0.052, +0.239 or +0.278, depending on the rule | 0: no recovered item fits both the figure-line allowance and the writer limit | No |
| Packing admitted rows into fewer bytes (admission, 13) | At most about +0.012 core text sufficiency (*inferred*) | Same pool limit | No |
| Eligibility (8) | Ceiling +0.034 on judged misses, from two per-company notes-scope choices, and only if every item were also ranked and admitted | — | No |
| Ranking (52) | Ceiling +0.175; all 52 rank below 10 in every asking topic's fused list | — | Out of V3: planner-query levers are deferred to V4 (criteria ledger row 1, section 16.4) |
| Writer selection (23), cited but not stated (17), admitted but not in view (2) | 0 to sufficiency and reach: the items already reach the pool or view | — | No |

A label check of the 17 "cited but not stated" items by one independent reader found 0 clear judge errors, 4
borderline and 13 correct; nothing was re-scored. Gains are ceilings: they assume no displacement.

**Outcome.** No lever qualified, and the owner accepted "no build" on 18 Dec 2026 (#1519 comment 7831605501). No
retrieval or figure change was built, the targeted paid check was not run, and the metered spend for this step was
zero. The losses in sections 16.1 and 16.2 stand as recorded.

### 16.9 The V3 baseline refresh under qs-v2 (20 Dec 2026)

12 development companies, one run, development set only (the companies the pipeline was tuned on): not a
generalisation claim. Held-out stays unspent. Eleven reports ran at commit `61583d2b`; one report comes from the
post-fix run at `a4e97a3b` (its first try stopped on a bug fixed afterwards). Bounds are one-sided 95% across companies
(t, df 11). Records: #1599 comment 7877650515 (values) and comment 7877958062 (owner sign-off and close); retrieval
#1519 comments 7670869935 and 7829287016. Spend USD 1.013 of a USD 2.00 ceiling (USD 0.150 of it an estimate until a
console check). Status: Measured, except where a line says screen.

**Later reconciliation (21 Dec 2026).** Section 16.11 adjusts the figure-accuracy upper estimate for a second
known error, as a separate note. The values in this section are unchanged and remain the values of record.

| Pillar | Line | Value, beside its target |
|---|---|---|
| Factual accuracy | Figure accuracy (headline) | human-adjusted (not blind), one run: 0.997 (upper estimate), bound 0.992, against a 0.97 target (bound target 0.92); blind 0.897, bound 0.853 |
| Factual accuracy | Figure accuracy, note | The adjusted value counts every blind accept outside the 24 seeded controls as correct. The owner's read found one such accept that was wrong (a wrong metric, not material), so 0.997 is an upper estimate. |
| Factual accuracy | Claim support | 0.964, bound 0.938, against a 0.97 target (bound target 0.92). Owner-corrected 0.989 (bound 0.975), shown beside it, is not a target value. The audit ran at Opus medium; bench-v1.3 was audited at high. |
| Factual accuracy | Internal consistency (separate diagnostic) | 0 errors: 612 figure lines, 747 narrative amounts |
| Factual accuracy | Scale path | caption path in 1 report (42 amounts, all correct); XBRL-scale path not exercised by this sample |
| Evidence integrity | Citation integrity | 12 of 12 reports open and replay, against a target of all |
| Evidence integrity | Citation faithfulness screen | 96 of 96 sampled claims supported, 0 flags; an uncalibrated screen, disclosed, not a target value |
| Operational | Reliability | 11 of 12 reports on the first try against a 0.95 target; the one miss was a bug fixed afterwards, and that report came out on rerun |
| Operational | Cost | mean USD 0.060, max 0.075 per completed report, against mean ≤ 0.10, max ≤ 0.15; USD 0.087 per completed report including the stopped first try, infrastructure and an estimate |
| Operational | Time | median 4:15, max 5:09, against a median ≤ 6:00 |
| Retrieval | #1519 question set, 96 development questions | hybrid Hit@10 68 of 96 (67 of 76 eligible), MRR@10 0.487 (0.613), complete@10 64 of 96; pre-15-Dec index; reported, no target. **Superseded 22 Dec 2026** by the corrected benchmark: 82 of 96, 0.633 and 75 of 96, from label corrections, not better retrieval (section 16.4) |
| Owner | Factual read of 3 whole reports | Owner factual read of 3 whole reports, against a target of no material error: 1 of 3 with no material error; the other two had one each. One presents an after-tax adjusted earnings measure as operating income; one states a conversion rate 1,000× off (per unit instead of per thousand of principal). The same conversion wording is in both bench-v1.3 reports for that company. |
| Deferred | Core-item coverage, readability, insight, preference | V4, not measured under qs-v2 |

**Clarification (21 Dec 2026), not a change of value.** The cost and time lines cover the 11 reports completed on the
first try at `61583d2b`; the post-fix report at `a4e97a3b` (USD 0.054, 5:24) is recorded beside them, not in them. Time
is wall-clock time per report. The USD 0.087 is the run's model spend divided by those 11 reports, including the
stopped first try and hung writer calls (USD 0.150 of it an estimate). Record: #1599 comment 7875171157.

Three lines are below target: claim support 0.964 against 0.97; 11 of 12 reports on the first try against 0.95; the
owner's read, 1 of 3 reports with no material error against a target of none.

**Against bench-v1.3** (section 16.1; the new run is a different version and is never pooled with it):

- Claim support 0.964 against 0.992 and 0.989 in the two bench-v1.3 runs (−0.028 / −0.025; A/A spread 0.017): a
  detectable decrease. The audit ran at Opus medium; bench-v1.3 was audited at high, so the decrease cannot be put
  down to the product alone.
- Blind figure accuracy 0.897 against 0.917 and 0.950 (−0.020 / −0.053; A/A spread 0.047): no detectable change.
- Cost mean USD 0.060 against 0.054; median time 4:15 against 3:35; 11 of 12 first try against 24 of 24.
- Demonstrated improvement: none. Latest observed is this run's values with their bounds. No significance claims on
  12 companies.

#### How the owner review worked, and why blind and adjusted differ

**What was sampled.** 360 figures and 360 claims, 30 of each per report (figures: currency amounts only).

**The automated chain**, kept apart from the owner's review: a blind number checker; a support judge (Sonnet, medium
effort); the claim-support audit (Opus, medium effort).

**The owner's review.** The owner's AI-assisted manual SEC filing review and final adjudication: the owner read the
actual filings, with an AI assistant helping (GPT Astra at medium reasoning effort; no model version is stated; a
separate use from the compared GPT-6.2 Astra arm), and made every verdict. The owner clarified the methodology on 21
December 2026. It covered:

- **Figures.** The blind checker accepted 323 and rejected 37. The owner reviewed all 37 (36 supported, 1 rejection
  upheld: a wrong metric) and 24 seeded controls (24 of 24 handled correctly). The 299 other accepts were not reviewed
  and count as correct, so 0.997 is an upper estimate.
- **Claims.** The owner reviewed the 13 claims the audit found unsupported (9 supported as qualified inferences, 4
  not). The 347 accepted claims were not reviewed, so 0.989 is owner-corrected and is not a gate value; the gate value
  is 0.964.

**Why blind 0.897 is lower.** Of the 37 rejections, 10 were never judged: the precision rule skips a figure stated with
fewer than 2 significant digits (all 10 owner-supported, by rounding). The other 27 were judged and not accepted (21
partly supported, 6 unsupported). Three mechanisms cause such rejections: the precision rule; sentence-level judging
(the whole sentence must be supported, not only the figure); and limited evidence context (the judge sees at most 6
keyword-searched passages, not the report's own citation, the filing or the XBRL fact). Limited context explains part
of the gap, not all of it; the records do not split the 27 by cause.

**Known false acceptances.** The owner's read found one blind-accepted figure that was wrong (a narrower line labelled
as debt; not material). A second is possible: a judge-accepted claim that sets two periods side by side was remarked
on in the owner's read, but linking that remark to the claim is an AI assistant's reading, not a record.

**Deviations.** The claim-support audit ran at Opus medium, not the high effort in the frozen text (owner amendment,
19 Dec 2026, before any judge call). One report comes from the post-fix run at `a4e97a3b`. One run, 12 companies,
development set only.

### 16.10 After the refresh: two findings, three fixes and a post-fix check

The owner's read in section 16.9 found two material errors. Three fixes followed; a post-fix check then replayed and
regenerated the affected reports. **Everything in this section is post-fix verification, not a value of record**:
the values of record stay those of section 16.9, unchanged, and nothing here is folded into them. Records: #1609
comments 7896153879 (replay), 7898061509 (paid regeneration and rerun), 7898945425 (owner decision on the second
report) and 7898995237 (close); #1600 comment 7898945606.

| Fix | Issue, pull request, commit | What it does |
|---|---|---|
| 1 | #1605, PR #1610, `2dc01ff7` | Operating income is checked against the row label the issuer presents; a value labelled as another measure is shown as a presentation note, not as operating income, and does not reach the highlights or derived metrics. Handles the first owner-read error. |
| 2 | #1608, PR #1613, `464ee8e1` | Withholds a sentence that prints a bare amount copied from a notes passage under a governing scale caption (rule N7, withholding v6). Nothing is converted; the report is not refused. Handles the second owner-read error (per unit instead of per thousand of principal). |
| 3 | #1614, PR #1615, `f3984ccf` | A first draft whose only findings are N7-only is accepted with those items withheld and no repair call (before, the empty repair patch refused the report). |

**Post-fix verification, not a value of record.** Each row shows the frozen value, the post-fix value and the target
apart.

| Line | Frozen value (section 16.9) | Post-fix value | Target |
|---|---|---|---|
| USD 0 replay at `464ee8e1`, the 12 reports of section 16.9 | — | operating-income item conflicting 1/1, highlight replaced by a note, the other 9 verified values unchanged; principal sentences withheld 1/1; caption conversions kept 42/42; correct claims suppressed 0; refusals 0/12; stored receipts open 12/12 (read-only, older policy); N7 items sent to repair 0 | as recorded in the replay record |
| First report, paid regeneration at `464ee8e1` | value shown as operating income | conflicting state; highlights row is a presentation note; offline replay matches; 0 sentences withheld; 0 refusals | conflicting, note, 0 refusals |
| Second report at `f3984ccf` | principal sentence shown, 0/1 withheld | 1/1 withheld; N7 items sent to repair 0; 0 refusals in the continuation; offline replay matches; opens | all withheld, 0, 0 |
| Spend | — | USD 0.148 | at most USD 0.30 |
| Owner check | — | 4 of 4 items confirmed (21 Dec 2026) | all items |

Post-fix verification, not a value of record, on the 24 bench-v1.3 reports (history, kept apart): operating-income
items conflicting 2/2; principal sentences withheld 2/2; correct claims suppressed 0; refusals 0/24.

**The second report.** The first paid attempt on the second report was refused: its first draft's only finding was
N7-only, fix 2 keeps such items out of the repair patch, so the patch was empty. That led to fix 3. This result is a
USD 0 continuation of a paid run that the spend guard stopped before its analysis call, rebuilt from that run's stored
paid replies and accepted by the owner. It has no analysis section, and the paid run did not exercise the all-N7-only
route, which is covered by the fix's tests and a stored-reply replay.

**Known limits** (V4 work, #1584):

- **K1.** Fix 2 withholds bare notes amounts; it does not convert them. Issuers whose notes scale is a sentence, or
  that have no notes caption, are not covered; the Step 0 measurement found no caption-only notes line under the notes
  title for 5 of the 9 issuers in that class. V4: #1607, #1611 (architecture review of how scale and other governing
  context stays attached).
- **K2.** An incorrect explicit scale word is not detected: 0 of 1,059 synthetic errors; none seen in stored claims.
  V4: #1612.
- **K3.** Items withheld only by rule N7 do not count toward the withholding cap, so a draft with many of them loses
  those sentences without a report refusal (outside the cap by construction; 4 of 4 tests).
- **K4.** The second error is withheld, not corrected. Withholding drops the whole sentence, including any correct
  value in it. In the second report the withheld sentence also held a correct per-share figure, dropped with it.

### 16.11 Reconciliation of the figure-accuracy estimate (21 Dec 2026)

**A later reconciliation, not a value of record and not a gate decision.** Section 16.9 stays as recorded: figure
accuracy, human-adjusted, 0.997 (upper estimate), bound 0.992. That value counts every blind accept outside the 24
seeded controls as correct, while the same section records one such accept that the owner's read of whole reports
found wrong. This note subtracts it. Records: #1599 comment 7877650515 (values) and #1604 (owner findings).

| Count | Figures |
|---|---|
| Sampled figures (30 per report, currency amounts only) | 360 |
| Blind accepts (24 seeded controls among them, 24 of 24 correct) | 323 |
| Blind rejections, all reviewed by the owner | 37: 36 supported, 1 upheld (an after-tax adjusted earnings measure shown as operating income) |
| Blind accepts found wrong later, by the owner's read of three whole reports | 1 (a narrower borrowings line labelled as total long-term debt; not material) |
| Figures counted correct | 323 − 1 + 36 = 358 |
| Reconciled figure accuracy | 358 / 360 = 0.994 (99.4%), an upper estimate |

- **Still an upper estimate.** The other 298 accepts outside the controls were not reviewed and count as correct.
- **No bound is given.** The 0.992 bound belongs to 0.997 and is not carried over; no new bound was computed.
- **Not deducted twice.** The 1,000× conversion-rate error of section 16.10 is not one of the 360 sampled figures: the
  sample drew the conversion price from that sentence, and the price was correct. It is a whole-report finding, not a
  figure-sample error.
- **Equal weights.** Each report contributes 30 figures, so the share of all 360 equals the mean across the 12
  companies.
- **Not compared with section 16.1.** The bench-v1.3 values come from an earlier run with no comparable adjustment.

The README shows 99.4% as its numerical-accuracy headline, with the review method beside it.

---

Copyright 2026 Junchen Wang. Licensed under the [Apache License 2.0](../LICENSE); see [NOTICE](../NOTICE).
