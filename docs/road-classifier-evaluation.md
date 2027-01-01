# Road-classifier evaluation protocol

## Purpose

This protocol measures whether the title-only road-work classifier discovers relevant procurement opportunities without flooding reports with unrelated tenders.

The classifier receives only the tender title. The gold label should reflect the actual procurement scope, checked against the official notice or technical specification when those are available.

Do not describe the 26 synthetic regression examples as market-accuracy evidence.

## Dataset cohorts

Keep two cohorts separate:

- `REPRESENTATIVE`: a defensible sample of all eligible `Works` tenders from a declared set of procuring entities and time period. Select records before running the classifier.
- `CHALLENGE`: deliberately difficult examples, including misleading location mentions, spelling variants, abbreviations, drainage, bridges, mixed-scope projects and weak descriptions. This is a stress test, not an estimate of market prevalence.

For the representative cohort, document the population, procuring entities, time window, sampling method and exclusions. Preserve natural class prevalence.

## Labels

Use exactly these gold labels:

- `DIRECT_ROAD_WORK`: physical construction, rehabilitation, maintenance or improvement of a public road, street, access road, highway or carriageway.
- `RELATED_INFRASTRUCTURE`: bridge, footbridge, culvert, causeway, drift, road drainage or closely associated road infrastructure.
- `POSSIBLE_MATCH`: plausibly road-related scope that should not count as confirmed direct road construction without review.
- `NOT_ROAD_WORK`: unrelated procurement, including facilities merely described as near, beside or along a road.

Use the official tender notice or technical scope when accessible and authorized. If only the title is available, set `label_basis=TITLE_ONLY`; if the official notice or scope was reviewed, set `label_basis=FULL_NOTICE`. Do not infer labels from classifier predictions.

If reviewers disagree, resolve the disagreement against the source and mark the row `ADJUDICATED`. Keep the reason in `notes`. Never silently convert a pending label into an evaluated label.

## Split and grouping rules

Every reviewed row belongs to `development` or `holdout`.

- Use development records to inspect errors and adjust the rules.
- Freeze holdout records before tuning. Do not tune against the holdout report.
- The sampler's `source_group` is based on normalized procuring entity plus normalized tender reference.
- If either procuring entity or tender reference is missing, the sampler isolates that row using the workbook SHA-256, worksheet and row number. It does not guess a family link.
- Entity normalization is limited to case-folding and whitespace normalization. Names such as "County X" and "County Government X" are not automatically treated as aliases; they remain separate groups.
- Before labeling, run the entity-alias candidate report against all source workbooks. It flags same-reference spellings differing only by punctuation or Unicode normalization. It is report-only; manually inspect candidates and approve any alias decision. It does not detect semantic name expansions.
- Reconciliation links groups sharing an NFKC/casefold title key in which Unicode punctuation is converted to spaces and whitespace is collapsed. Hyphens, dashes and full stops link, while "Road A-B" remains distinct from "Road AB".
- The broad split-link key never deduplicates observations. Observation identity retains punctuation.
- Same-title records with different procuring entities or different cohorts remain separate observations; only their split is linked.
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
| `source_group` | Stable tender/addendum family key |
| `procuring_entity` | Procuring entity copied from the source workbook |
| `source_reference` | Source workbook, worksheet and row or an authorized source URL |
| `label_basis` | `TITLE_ONLY` or `FULL_NOTICE` |
| `reviewer` | Reviewer identifier, not a personal email address |
| `reviewed_at_utc` | ISO-8601 timestamp with timezone |
| `review_status` | `PENDING`, `REVIEWED` or `ADJUDICATED` |
| `notes` | Optional concise reason or adjudication note |

The reconciliation tool requires this exact schema. Duplicate headers, missing columns, unexpected columns, malformed quotes, embedded line breaks and rows with extra or missing cells are rejected. Add new metadata columns to the schema explicitly rather than allowing the tool to discard them.

The evaluator excludes `PENDING` rows from metrics and reports how many were excluded. Its data-quality gate checks all rows—including pending rows—for source-group and normalized-title split leakage. It catches accidental dataset mistakes; it is not a security guarantee, because manually changing titles or group IDs can evade the check.

## Privacy, provenance and repository hygiene

- Use sources you are authorized to access and retain.
- Preserve source documents in the evidence store under the existing evidence controls.
- Evaluation CSVs should contain titles, the procuring entity, small review metadata and source references—not full procurement packs.
- Do not commit customer data, restricted notices, personal data, credentials or downloaded source documents.
- Local evaluation datasets belong under `data/`, which is Git-ignored.
- Formula-like text is apostrophe-prefixed in spreadsheet-facing CSV output. The JSON audit retains the source text used by the reconciliation process.

## Running the evaluation

From the project root, after installing the project in editable mode:

~~~bash
python evaluate_road_classifier.py --input data/road-classifier-reconciled-v3/reconciled.csv
~~~

Save a machine-readable report without overwriting an existing report:

~~~bash
python evaluate_road_classifier.py \
  --input data/road-classifier-reconciled-v3/reconciled.csv \
  --output reports/road-classifier-evaluation.json
~~~

The report provides results separately for each split and cohort, including confusion matrices, per-class precision/recall/F1, macro metrics, candidate-detection precision/recall, false-candidate rate and misclassified records with their source references.

Do not publish a single accuracy figure without the sample size, cohort, time window, population and label basis. A small dataset is useful for discovering bugs, not for claiming market coverage.

## Classifier change history

- **2027-01-01:** Recognize the English verb form `upgrading` in addition to `upgrade`, `upgrades` and `upgraded`. This changes candidate discovery: a title such as `UPGRADING OF MOMBASA ROAD` is now retained as `DIRECT_ROAD_WORK`. The scanned title `UPGRADING TO BITUMEN STANDARD OF TETU ROAD` also matches the existing `bitumen` road-action token; it is not, by itself, proof that the malformed `upgrading` inflection caused that row to be excluded. Keep previously generated pilot reports and frozen review samples unchanged; generate separately named outputs when adopting this rule change. This is a rule correction, not evidence that all newly retained titles are relevant road projects.

## Preparing representative samples from local workbooks

The sampler selects tender-family groups from all rows whose procurement category is `Works`. It does not call the road classifier when selecting records.

~~~bash
python prepare_road_classifier_review.py \
  --source data/apiactive-tenders.xlsx \
  --output data/road-classifier-reviewed.csv \
  --sample-groups 200 \
  --holdout-fraction 0.25 \
  --seed 20261231
~~~

The sampler:
- chooses groups randomly with a reproducible seed;
- groups by normalized procuring entity plus normalized tender reference;
- isolates rows where either identity field is missing using source SHA-256, worksheet and row;
- records the procuring entity and workbook/worksheet/row source reference;
- marks every row `PENDING`;
- does not store the workbook itself.

The sample size is a number of groups, not necessarily the number of rows. The initial sample represents only the source workbook population and coverage. Record its limitations, especially if it contains one portal, one county or one time period.

## Reconcile multiple samples before labeling

Independently sampled workbooks can contain the same tender family or exact same title. Independent 25% holdout assignments create a split conflict when a shared item is holdout in one sample and development in another.

Run reconciliation before manual review:

~~~bash
python review_road_classifier_entity_aliases.py \
  --source data/apiactive-tenders.xlsx \
  --source data/apiactive-tenders2.xlsx \
  --output reports/road-classifier-entity-alias-candidates.json

python reconcile_road_classifier_reviews.py \
  --input data/road-classifier-reviewed-v2.csv \
  --input data/road-classifier-reviewed-apiactive-tenders-2-v2.csv \
  --output-dir data/road-classifier-reconciled-v3
~~~

The alias report reads each source workbook into one byte snapshot, hashes those exact bytes and parses that same snapshot. It is report-only and never changes procurement identity.

The reconciliation tool writes three validated files—`reconciled.csv`, `audit.json` and `summary.json`—to a temporary folder beside the requested destination. It publishes the complete folder with one same-filesystem rename and refuses to overwrite an existing destination folder.

The reconciliation tool:

- requires at least two inputs and never edits them;
- groups copies by `source_group` and gives a group holdout if any source assigns it to holdout;
- links source groups with the same NFKC/casefold/punctuation-to-space title key into one split component; holdout wins across that component too;
- does not merge records merely because titles match when their source groups/entities differ;
- collapses only duplicate observations with the same `source_group` and normalized title;
- retains distinct titles in one tender family as separate observations under one split;
- keeps same-title observations in different cohorts separate while linking their split;
- rejects a source group that has conflicting procuring entities or conflicting cohorts;
- rejects reviewed development rows that would be moved into holdout, because those rows may already have influenced rule design;
- compares equivalent timezone timestamps as the same instant, but rejects conflicting review annotations;
- preserves every contributing record ID, source reference, entity and review annotation in the audit;
- records input fingerprints, final title components and a hash of the reconciled CSV;
- reads each input CSV once, hashing the exact bytes it parses;
- validates the staged CSV and JSON artifacts before publication;
- refuses to overwrite inputs or an existing output directory; failed staging directories are cleaned up.

### Holdout-size consequence

Holdout-wins is deliberately conservative and can enlarge the holdout. If one identical group is independently assigned in two separate 25% splits, the chance that at least one copy is holdout is:

`1 - (0.75 × 0.75) = 43.75%`

That is the conditional probability for a group present in both samples, not the overall holdout fraction. More overlapping samples can increase the final holdout further. Report the final counts; do not assume the reconciled holdout remains 25%.

### Preserve the sampled inputs

The two v2 sampled CSVs are frozen inputs for this reconciliation revision. Do not regenerate them merely because split-link normalization changed. Reconcile them into a new, previously unused output directory. Older v1 CSVs that lack `procuring_entity` or use reference-only group IDs remain incompatible and should stay historical.

After reconciliation, inspect the alias-candidate JSON and resolve every candidate manually. Then verify the reconciliation counts and final development/holdout assignments. Only after those checks should you label development records; keep holdout untouched. If a holdout is inspected and then used to change classifier rules, retire it and collect a fresh holdout.

### When every sampled row is still pending

A fresh sample is expected to contain only `PENDING` rows. Evaluation returns `AWAITING_REVIEW` and calculates no accuracy metrics until human labels and review metadata are supplied. Review a small set from development first. Never tune against holdout errors.
