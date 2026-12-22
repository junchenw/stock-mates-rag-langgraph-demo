# Evidence walkthrough

This walkthrough follows four examples from a [sample Rocket Lab report](../examples/sample-report.md) back to their
supporting evidence. It explains how Stock Mates handles reported figures, calculations, potentially misleading
numbers and narrative claims.

The sample is a single development case and demonstrates how the pipeline works. See
[Evaluation section 11](EVALUATION.md#11-the-sample-report-check) for its verification results.

Reported figures (`F#`) identify the filing, accession number and reporting period. Calculated figures explain how
their values were derived. Cited passages (`P#`) include the section title and an excerpt to help locate the original
text in [SEC EDGAR](https://www.sec.gov/edgar/search/).

## 1. A reported figure: operating income

The "Financial highlights" table shows year-to-date operating income and links [F4](../examples/sample-report.md#f4).
The figure line says where the value comes from: the tagged XBRL value in the latest quarterly report, for the nine
months to 30 Sep 2026. Code, not the model, put that value on the page, and the receipt seals the observation it came
from, so replay checks it again.

The value is shown as operating income only because the issuer's own statement row is labelled as operating income.
That check was added after the owner found, in another company's report, a value labelled as a different measure shown
as operating income ([EVALUATION section 16.10](EVALUATION.md#1610-after-the-refresh-two-findings-three-fixes-and-a-post-fix-check),
fix 1). In that case the highlight now becomes a presentation note instead.

## 2. A calculated figure: free cash flow

Stock Mates calculates free cash flow from two reported figures for the nine months ended 30 September 2026.

| Component | Evidence |
|---|---|
| Operating cash flow | [F8](../examples/sample-report.md#f8) |
| Capital expenditure | [F9](../examples/sample-report.md#f9) |
| **Free cash flow** | [F10](../examples/sample-report.md#f10) |

The free cash flow row in the financial highlights shows the inputs to two decimal places. Stock Mates calculates using
the original unrounded XBRL values before rounding the result for display. This explains why subtracting the more
heavily rounded figures in F8 and F9 can produce a slightly different result.

All 12 calculated figures in this report were independently recomputed from their stored inputs and matched within
rounding tolerance. All 35 reported figures matched their filing values.

## 3. A safeguard: the withheld sentence

The evidence view's limitations list says "1 claim(s) withheld by numeric policy". The writer drafted a sentence that
copied a rate from a passage in the notes without the notes' scale (the financial statements' heading says what unit
the numbers are in, and the sentence did not). Rule N7 withholds such a sentence: nothing is converted, and the report
is not refused. The same sentence also held a correct per-share price, which was dropped with it: withholding removes the whole sentence.
The readable view does not mention the withheld sentence; the evidence view counts it.

## 4. A narrative claim

The first sentence under "Competitive position and rivals" has no amount. It says the annual report describes highly
competitive industries and larger rivals, and cites [P4](../examples/sample-report.md#p4). The passage line gives
the section title and a short quote, the readable view's source list names the filing, and the evidence view gives the
full cited text. For a sentence like this, the code checks that the citation resolves to an admitted passage; whether
the sentence is faithful to it was screened by an AI reviewer, not proven.

## What the checks establish, and what they cannot

### What the checks establish

In this sample report:

- All 35 reported figures matched their tagged filing values.
- All 12 calculated figures matched independent recalculations.
- All 57 narrative amounts appeared in their cited passages with matching scale words.
- Citations resolved to stored evidence, and offline receipt replay reproduced the report.

### What the checks cannot establish

A valid citation does not guarantee that a sentence accurately represents its source.

For example, two sentences in this report refer to the latest quarterly report but cite the June 2026 filing instead
of September 2026. The September filing does not repeat these passages, so the source attribution is inaccurate.

Automated checks can also miss incorrect units, misleading interpretations and important omissions. Receipt replay
verifies reproducibility and integrity. Assessing meaning still requires judgement.

This sample contains no analysis paragraphs because the optional analysis step did not complete.
