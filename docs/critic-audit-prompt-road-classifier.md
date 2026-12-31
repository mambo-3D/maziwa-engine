# Independent critic review — Maziwa road discovery and evaluation

You are reviewing the public repository `https://github.com/mambo-3D/maziwa-engine`.

Review branch: `feature/road-classifier-evaluation`.
Parent implementation: `feature/road-work-classifier` at commit `178cc8d07a87029e812174ffbe3cc460ab81df5c`.

Your task is to challenge the engineering and product decisions, not to praise the work. Do not modify files, push commits, create branches, merge pull requests or change repository settings. Use a disposable clone and synthetic/local scratch files only. Do not access, request or expose private user data.

## 1. Inspect the actual repository

Read the implementation, tests, docs and current PR diff. Do not rely on this prompt as proof that a feature works. Confirm exact paths, functions, line numbers and behavior.

## 2. Adversarially review the classifier

Inspect `src/maziwa/ingestion/road_classifier.py` and its integration with Excel extraction and reporting.

Try false positives and false negatives, including:
- road asset words in unrelated contexts;
- schools, clinics, offices, markets and houses merely located near a road;
- road signs, road safety, consultancy, supervision and materials;
- bridges, culverts, drifts, drainage and flood-control works;
- Kenyan procurement spelling, abbreviations, shorthand, local phrasing and mixed English;
- compound or multi-lot titles;
- road terms separated from actions by long descriptive phrases;
- titles with no explicit road word but a clearly road-related scope;
- non-road facilities that contain words such as "maintenance", "construction" or "access".

Determine whether the four class definitions are operationally distinct and whether `POSSIBLE_MATCH` is a useful review bucket or just a catch-all. Test both false-positive control and recall. Do not invent real Kenyan terminology or claim coverage without evidence.

## 3. Review the evaluation harness and protocol

Check:
- CSV validation and error messages;
- label status and label-basis handling;
- confusion matrix calculations;
- candidate precision/recall and NOT_ROAD_WORK false-positive rate;
- representative versus challenge cohort separation;
- development/holdout separation and source-group leakage prevention;
- whether duplicate tenders, amendments or related notices can leak across splits;
- whether the report makes statistically unsupported claims;
- whether errors preserve enough source reference to investigate them;
- whether the harness can accidentally evaluate a biased or incomplete sample.

Run the tests in a disposable environment. Add scratch adversarial cases for your own analysis, but do not commit them.

## 4. Review the data collection design

Is selecting a representative sample from the full `Works` population sufficient? What sampling frame, time window, county coverage, source coverage and review procedure are missing? How should low-frequency but commercially important road opportunities be represented without corrupting prevalence estimates? Recommend a practical first sample size and a defensible way to sample and adjudicate.

Distinguish an estimate of performance on a sampled population from a deliberately difficult challenge set. Do not merge their metrics.

## 5. Review the wider Maziwa product

Assess the complete business pipeline:

`Source → Observation → Interpretation → Finding → Report`

The V5 evidence/database foundation and the procurement road-discovery capability are separate dimensions. Evaluate:
- evidence integrity versus source authenticity;
- acquisition and freshness;
- extraction and classification coverage;
- chronology and deadline alerts;
- entity resolution;
- report usefulness to Kenyan road contractors and suppliers;
- traceability, uncertainty and human review;
- operational/legal source-access boundaries;
- what is demonstrable now versus what is only planned.

Do not claim the other seven spider legs are implemented. Identify what a paying contractor would actually receive and what remains manual.

## 6. Required report

Return:

1. Overall verdict from 0–10, with separate scores for engineering quality, discovery quality and product readiness.
2. Architecture map: what is implemented, partial and absent.
3. P0–P3 findings, each with exact file path, line/function, reproduction and consequence.
4. Adversarial classifier matrix: input title, predicted class, expected class, result and why.
5. Evaluation-harness audit, including metric arithmetic and leakage concerns.
6. Data collection plan with sample design and reviewer/adjudication process.
7. Five highest-value changes ordered by impact and effort.
8. One next milestone that proves customer value rather than merely adding infrastructure.

Be direct. Separate confirmed defects from suggestions and unknowns. Do not invent test results, sample statistics, market data, customer demand or legal conclusions. State clearly that the synthetic test suite is not a real-market accuracy study.
