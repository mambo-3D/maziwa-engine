# Critic audit: Maziwa road-classifier dataset reconciliation v2

Review branch `feature/road-classifier-reconciliation`. Do not modify the repository. Audit the implementation and report findings only.

## Files in scope

- `src/maziwa/evaluation/reconciliation.py`
- `src/maziwa/evaluation/sampling.py`
- `reconcile_road_classifier_reviews.py`
- `tests/test_road_classifier_reconciliation.py`
- `tests/test_road_classifier_sampling.py`
- `src/maziwa/evaluation/road_classifier.py`
- `src/maziwa/reporting/csv_export.py`
- `docs/road-classifier-evaluation.md`

## Problem context

Two independently sampled pending CSVs previously contained 400 rows, 359 shared-universe source groups, 41 groups duplicated across files, and 17 group-level split conflicts. The same 41 groups also had identical normalized titles and the same procuring entity. Those historical files were generated with an older sampler and must not be used with the revised strict schema.

The new sampler includes procuring_entity and creates source_group from normalized procuring entity plus normalized tender reference. If either identity field is missing, it isolates the row using source workbook SHA-256, worksheet and row. The workbooks and sample CSVs are local; do not ask for or upload them.

## Intended invariants

1. Original input CSVs are never modified or overwritten.
2. A tender family is identified by source_group generated from normalized procuring entity plus normalized tender reference.
3. Missing procuring entity or tender reference produces a source-scoped isolated group; do not guess identity.
4. All records sharing a source_group share one split.
5. All records with an identical case/whitespace-normalized title share one split, even when their source_group, entity or cohort differs. This protects the title-only classifier from same-title development/holdout leakage.
6. Same-title records from distinct source groups/entities remain distinct observations; same-title records in different cohorts stay in their original cohorts.
7. Holdout wins across source-group and title-linked components.
8. Any reviewed development record that would move into holdout causes reconciliation to fail closed.
9. Deduplicate only the same source_group + normalized title observation.
10. Duplicate observations merge only when review annotations agree. Timestamp offsets denoting the same instant compare equal. Different labels, bases, reviewers, statuses, or notes must not be silently merged.
11. A source_group with multiple normalized procuring entities or multiple cohorts is rejected.
12. Duplicate headers, unknown columns, malformed CSV quoting, embedded field newlines, extra cells and missing cells are rejected.
13. Formula-like CSV text is neutralized for spreadsheet use, while the JSON audit retains the source values.
14. All input record IDs, source references, entities, labels, review metadata and notes are preserved in the audit.
15. Outputs do not overwrite pre-existing files; an exception or KeyboardInterrupt during writes removes outputs already created by that run.
16. The reconciled CSV is accepted by the current evaluator without changing evaluator semantics.
17. Pending rows remain pending; reconciliation never creates labels or accuracy metrics.
18. Audit and canonical observation selection are independent of input argument order.

## Attack scenarios to reproduce with synthetic CSVs

- Same normalized title under two references, one development and one holdout.
- Same title across representative and challenge cohorts.
- Same tender reference under two procuring entities.
- Blank tender references in two different workbooks with the same worksheet and row numbers.
- Missing entity but populated tender reference.
- Reviewed development row forced into holdout by a same-group or same-title link.
- Quoted and unquoted malformed quote sequences; quoted multiline field.
- Duplicate split header, unknown extra county column, extra row cell and missing row cell.
- Duplicate observation with conflicting label, reviewer, timestamp or notes.
- Equivalent timestamps written as Z and +00:00.
- Formula-like title, entity and notes fields.
- KeyboardInterrupt during second output and disk failure during third output.
- Same title across cohorts; verify records remain separate but share the split.
- Run the reconciled CSV through the existing evaluator.
- Reverse input argument order and compare canonical rows, audit components and source provenance.

## Questions for the review

- Is source_group derivation safe and reproducible for all identity-field combinations?
- Does exact-title linking close all direct title leakage paths, including transitive links across several tender groups?
- Can normalization create false title matches or miss obvious same-title variants?
- Is the holdout-wins policy applied consistently through all connected title components?
- Does reviewed-row protection detect every reassignment, including transitive title links?
- Is the observation identity key sound when same tender families have multiple title variants?
- Does entity-aware grouping avoid merging separate procuring entities while still linking their identical titles for split purposes?
- Is the CSV parser genuinely fail-closed for the malformed examples?
- Is spreadsheet formula neutralization effective without materially altering classifier behavior?
- Are all source record IDs, original assignments, source references and annotations recoverable from audit JSON?
- Can partial writes survive any ordinary exception, disk error or interruption?
- Do summary counts distinguish group-level conflicts from title-linked split conflicts correctly?
- Does the evaluator accept reviewed and pending reconciled rows with the extra procuring_entity column?
- Are the tests asserting important behavior rather than only implementation details?

## Output format

Start with APPROVE, APPROVE WITH CHANGES, or REJECT.

Order findings by severity:
- P0: data loss, silent split leakage, materially false evaluation.
- P1: important identity, provenance, or data-integrity defect.
- P2: edge case, test gap, or maintainability issue.
- P3: minor clarity issue.

For every finding, provide file/function/line, reproducible scenario, impact, minimal remediation and a regression test.

Do not report stylistic preferences as correctness defects. Distinguish code defects from limitations that can only be checked against the private local workbooks. Do not claim market accuracy.

Finish with the three highest-priority remaining changes and whether the revised sampler plus reconciliation tool are safe to use on newly regenerated pending samples.
