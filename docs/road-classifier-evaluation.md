# Road-classifier evaluation protocol

## Purpose

This protocol measures whether the title-only road-work classifier discovers relevant procurement opportunities without flooding reports with unrelated tenders.

The classifier receives only the tender title. The gold label should reflect the actual procurement scope, checked against the official notice or technical specification when those are available. This lets the evaluation expose opportunities whose road-related scope is not obvious from the title.

Do not describe the 26 synthetic regression examples as market-accuracy evidence.

## Dataset cohorts

Keep two cohorts separate:

- `REPRESENTATIVE`: a defensible sample of all eligible `Works` tenders from a declared set of procuring entities and time period. Select records before running the classifier. Do not select only titles that already contain "road", "bridge", or known road keywords.
- `CHALLENGE`: deliberately difficult examples, including misleading location mentions, spelling variants, abbreviations, drainage, bridges, mixed-scope projects and titles with weak descriptions. This is a stress test, not an estimate of market prevalence.

For the representative cohort, document the population, procuring entities, time window, sampling method and exclusions. Preserve the natural class prevalence; do not rebalance it and then present its precision as a real-world estimate.

## Labels

Use exactly these gold labels:

- `DIRECT_ROAD_WORK`: the procurement scope is physical construction, rehabilitation, maintenance or improvement of a public road, street, access road, highway or carriageway.
- `RELATED_INFRASTRUCTURE`: the scope is bridge, footbridge, culvert, causeway, drift, road drainage or closely associated road infrastructure, but is not straightforward direct road-surface work.
- `POSSIBLE_MATCH`: the scope is plausibly road-related (for example road-safety materials or road-work supervision) but should not be counted as a confirmed direct road construction opportunity without review.
- `NOT_ROAD_WORK`: unrelated procurement, including facilities merely described as being near, beside or along a road.

Use the official tender notice or technical scope when accessible and authorized. If only the title is available, set `label_basis=TITLE_ONLY`; if the official notice or scope was reviewed, set `label_basis=FULL_NOTICE`. Do not infer the label from the classifier's prediction.

If reviewers disagree, resolve the disagreement against the source and mark the row `ADJUDICATED`. Keep the reason in `notes`. Never silently convert a pending label into an evaluated label.

## Split and grouping rules

Every reviewed row belongs to either `development` or `holdout`.

- Use development records to inspect errors and adjust the rules.
- Freeze holdout records before tuning. Do not tune against the holdout report.
- Keep a tender and all its addenda, repeated observations or near-duplicate source records in one split by assigning the same `source_group`.
- The evaluator rejects source groups that cross split or cohort boundaries.
- If holdout results are used to change rules, retire that holdout and collect a new untouched holdout for the next measurement.

## CSV format

Start from [the blank CSV template](templates/road-classifier-labels.csv).

Required columns:

| Column | Meaning |
|---|---|
| `record_id` | Unique stable row identifier within this dataset |
| `title` | Tender title passed to the classifier |
| `gold_label` | Human-reviewed actual scope label |
| `split` | `development` or `holdout` |
| `cohort` | `REPRESENTATIVE` or `CHALLENGE` |
| `source_group` | Stable tender/addendum family key used to prevent split leakage |
| `source_reference` | Official URL or internal reference to the authorized source |
| `label_basis` | `TITLE_ONLY` or `FULL_NOTICE` |
| `reviewer` | Reviewer identifier, not a personal email address |
| `reviewed_at_utc` | ISO-8601 timestamp with timezone |
| `review_status` | `PENDING`, `REVIEWED` or `ADJUDICATED` |
| `notes` | Optional concise reason or adjudication note |

The evaluator excludes `PENDING` rows and reports how many were excluded. It validates labels, timestamps, duplicate IDs and split leakage.

## Privacy, provenance and repository hygiene

- Use sources you are authorized to access and retain.
- Preserve the source document in the evidence store under the existing evidence controls.
- The evaluation CSV should contain only the title, small review metadata and a source reference—not the full procurement pack.
- Do not commit customer data, restricted notices, personal data, credentials or downloaded source documents.
- Local evaluation datasets should be kept under `data/`, which is ignored by Git.
- Keep source references sufficiently precise that a reviewer can reopen the evidence without embedding the source document in the repository.

## Running the evaluation

From the project root, after installing the project in editable mode:

```bash
python evaluate_road_classifier.py --input data/road-classifier-reviewed.csv
```

Save a machine-readable report without overwriting an existing report:

```bash
python evaluate_road_classifier.py \
  --input data/road-classifier-reviewed.csv \
  --output reports/road-classifier-evaluation.json
```

The report provides results separately for each split and cohort, including:

- confusion matrix and per-class precision, recall and F1;
- macro precision, macro recall and macro F1;
- candidate-detection precision and recall, where the three candidate labels are positive;
- false-candidate rate among true `NOT_ROAD_WORK` records;
- every misclassified row with its source reference;
- low-support warnings for classes with fewer than five evaluated records.

Do not publish a single accuracy figure without the sample size, cohort, time window, population and label basis. A tiny dataset is useful for discovering bugs, not for claiming market coverage.

## First practical collection

Start with a representative sample selected from the full `Works` procurement population for a clearly stated county/source and period. Add a separate challenge cohort with hard positives and hard negatives. Have at least two people independently label a subset, adjudicate disagreements, and keep the holdout group untouched.

The first report is a baseline. Do not invent pass thresholds before seeing the class distribution and error types.


## Preparing a representative sample from a local workbook

The repository includes a sampler that selects tender-reference groups from
all rows whose procurement category is `Works`. It does not call the road
classifier when selecting records.

```bash
python prepare_road_classifier_review.py \
  --source apiactive-tenders.xlsx \
  --output data/road-classifier-reviewed.csv \
  --sample-groups 200 \
  --holdout-fraction 0.25 \
  --seed 20261231
```

The sampler:
- chooses groups randomly with a reproducible seed;
- keeps rows with the same normalized tender reference in one split;
- marks every row `PENDING`;
- records the workbook filename and worksheet row as a source reference;
- stores only titles and review metadata in the CSV.

The sample size is a number of tender-reference groups, not necessarily the
number of rows. Missing tender references are isolated rather than guessed.
The generated CSV is local under `data/`, which is Git-ignored. The workbook
is not uploaded or copied by the sampler.

The initial sample is a population baseline only to the extent that the source
workbook itself represents the declared Works population. Record its coverage
limitations, especially if it contains only one portal, one county or one
time period.


## When every sampled row is still pending

A freshly generated review sample is expected to contain only `PENDING` rows.
Running the evaluator before labelling will produce an `AWAITING_REVIEW`
status, report the number of pending rows and calculate no accuracy metrics.
The CLI exits with status code `2` for this expected not-yet-evaluable state;
it does not print a Python traceback or invent labels.

You do not need to label all 200 rows before the first development check.
Review a small initial set from the `development` split, fill the required
review fields, and leave the `holdout` rows untouched. The evaluator will
report metrics only for the reviewed development records and count the
remaining pending records separately. Never use holdout errors to tune rules.
