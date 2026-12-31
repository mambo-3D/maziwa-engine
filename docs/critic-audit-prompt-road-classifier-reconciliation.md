# Critic audit: Maziwa road-classifier reconciliation v3

Review branch `feature/road-classifier-reconciliation`. Do not modify the repository. Audit implementation and report findings only.

## Files in scope

- `src/maziwa/evaluation/reconciliation.py`
- `src/maziwa/evaluation/title_normalization.py`
- `src/maziwa/evaluation/road_classifier.py`
- `src/maziwa/evaluation/sampling.py`
- `src/maziwa/evaluation/entity_aliases.py`
- `reconcile_road_classifier_reviews.py`
- `review_road_classifier_entity_aliases.py`
- `tests/test_road_classifier_reconciliation.py`
- `tests/test_road_classifier_sampling.py`
- `tests/test_road_classifier_entity_aliases.py`
- `docs/road-classifier-evaluation.md`

## Problem context

Two local v2 review CSVs already exist and are intentionally frozen. Do not regenerate or request those files. Reconciliation now uses a broader title-link key because near-identical punctuation and Unicode variants can otherwise cross development and holdout. The broad key must never merge distinct observations.

The two source workbooks and both v2 CSVs remain local to the operator. Do not ask for or upload them. Code-level review must distinguish what can be verified with synthetic data from alias coverage and split counts that require the local workbooks.

## Intended invariants

1. Original input CSVs are never modified.
2. Each input CSV is read once as bytes; SHA-256 is calculated from those exact bytes, and parsing uses that same byte snapshot.
3. Each workbook used by the sampler or alias report is read once as bytes; hashing and parsing use the same byte snapshot.
4. A tender family is identified by the sampler's normalized procuring-entity plus normalized tender-reference key. Missing identity fields isolate the row by workbook SHA-256, worksheet and row.
5. Same tender reference under different procuring entities does not cause automatic entity merging.
6. The shared title split key uses Unicode NFKC normalization, case-folding, Unicode punctuation-to-space conversion, and whitespace collapse.
7. The split key is used only to link split assignments. It must not be used for observation deduplication.
8. `Road A-B`, `Road A—B`, `Road A–B`, and `Road A.B` link to the same split component. `Road AB` remains distinct.
9. Unicode canonically equivalent text (for example, composed and decomposed accented characters) links.
10. Same split-linked title across different groups, entities or cohorts remains multiple distinct observations; only split assignment is linked.
11. All records sharing a source_group share one split. Holdout wins across the source-group and transitive title-link components.
12. A reviewed development record that would move to holdout causes reconciliation to fail closed.
13. Duplicate observations merge only when review annotations agree; timezone-equivalent timestamps compare as the same instant.
14. The evaluator independently checks every row, including PENDING rows, for source-group and normalized-title leakage before scoring.
15. The evaluator gate is a data-quality check, not a security guarantee. Manual edits to both title and group identifiers can evade it.
16. Entity-alias candidates are report-only. The report flags same tender reference + same NFKC/casefold/alphanumeric entity key + different current normalized spellings. It never merges or rewrites entities.
17. The alias report does not promise to detect semantic expansions such as "County X" versus "County Government X". Those need manual research.
18. Reconciliation writes reconciled.csv, audit.json and summary.json into a temporary directory beside the final destination, validates all three, then publishes the folder with one same-filesystem rename.
19. An existing output directory is rejected. A failed staging run is removed. Do not claim forced-process-kill protection.
20. Strict CSV validation, formula neutralization, provenance auditing, deterministic ordering, and pending-label preservation remain intact.

## Synthetic attack and regression scenarios

- Hyphen, em dash, en dash, full stop and Unicode-equivalent title spellings across different groups and opposite splits.
- Verify those rows are linked but remain separate observations.
- Verify `Road A-B` does not link to `Road AB`.
- Same source_group with punctuation variants must retain separate observations.
- Evaluator rejects title-linked records in opposite splits, including when the rows are both reviewed.
- Evaluator checks pending rows too.
- Source group split or cohort conflict remains rejected.
- Same tender reference under distinct procuring entities remains distinct.
- Alias report flags `KeRRA` versus `KeRRA.` for the same normalized tender reference.
- Alias report does not flag unrelated names such as County Alpha and County Beta just because they share a reference.
- Alias report does not infer semantic name expansions.
- Hash and parse each input CSV from one read; compare the reported hash with the exact bytes read.
- Hash and parse each workbook from one read in both sampler and alias report.
- Existing output directory is not overwritten.
- Inject an exception during staged output writing and confirm no final directory is published and the staging folder is removed.
- Validate the staged CSV hash, row count, audit JSON and summary JSON before rename.
- Reviewed development rows cannot be remapped to holdout.
- Reconciliation output is accepted by the evaluator.
- Audit and canonical output remain independent of input argument order.
- Malformed CSV headers, quoting, line breaks and cell counts are rejected.
- Formula-like input is safe in CSV while audit retains the original value.

## Questions

- Does the title normalization exactly implement the stated NFKC/casefold/punctuation-to-space rule?
- Is the shared normalization used by both reconciliation and evaluator, avoiding drift?
- Is the split key isolated from observation identity everywhere, including counts and audit semantics?
- Could Unicode or punctuation normalization produce an unacceptable false match? Are those links split-only as required?
- Does the evaluator gate all rows before excluding pending rows from metrics?
- Does the gate correctly distinguish split leakage from allowed same-title observations in one split?
- Is the alias report sufficiently conservative, transparent and reproducible? Does it avoid claiming semantic alias detection?
- Are workbook and CSV hashes tied to the exact byte snapshots parsed?
- Is the temporary output directory on the same filesystem as the destination, and is publication one directory rename after validation?
- Are there any remaining paths where an old three-output-path CLI or old exact-title policy is documented?
- Are local-data-dependent conclusions clearly separated from synthetic-test results?

## Output format

Start with APPROVE, APPROVE WITH CHANGES, or REJECT.

Order findings by severity:
- P0: data loss, silent split leakage, materially false evaluation.
- P1: important identity, provenance, or data-integrity defect.
- P2: edge case, test gap, or maintainability issue.
- P3: minor clarity issue.

For every finding, provide file/function/line, reproducible scenario, impact, minimal remediation and a regression test.

Do not report style preferences as correctness defects. Do not claim local workbook alias coverage or market accuracy without those local results.

Finish with the three highest-priority remaining changes and whether the code is ready for the operator to run the alias report and v3 reconciliation on the frozen v2 CSVs.
