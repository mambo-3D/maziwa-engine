# Critic audit: Maziwa road-classifier dataset reconciliation

You are reviewing a proposed data-integrity feature in the Maziwa Intelligence Engine. Review the implementation on branch \`feature/road-classifier-reconciliation\`, based on \`feature/road-classifier-evaluation\`.

## Scope

Inspect these files and their interaction with the existing evaluation system:

- \`src/maziwa/evaluation/reconciliation.py\`
- \`reconcile_road_classifier_reviews.py\`
- \`tests/test_road_classifier_reconciliation.py\`
- \`src/maziwa/evaluation/road_classifier.py\`
- \`src/maziwa/evaluation/sampling.py\`
- \`docs/road-classifier-evaluation.md\`

Do not modify the repository. Produce a review only.

## Problem being solved

Two local review CSVs were independently sampled from two procurement workbooks. Each contains 200 pending rows. The observed comparison found:

- 41 shared \`source_group\` values;
- all 41 shared groups had identical case/whitespace-normalized titles;
- 24 shared groups had the same split;
- 17 shared groups crossed the split boundary, with one copy in development and one in holdout;
- all sampled rows were pending, so no accuracy estimate exists yet.

The source workbooks and CSVs are local and must not be uploaded or committed. Treat these figures as a scenario to test the logic against, not as constants in the implementation.

## Intended invariants

1. Original review CSVs must remain unchanged.
2. \`source_group\` is the grouping boundary for split isolation.
3. If any source assigns a group to \`holdout\`, the reconciled group must be \`holdout\` everywhere. This is a conservative leakage-prevention policy.
4. A group assigned to both \`REPRESENTATIVE\` and \`CHALLENGE\` must fail closed; the tool must not choose one cohort silently.
5. Duplicate observations are identified by \`source_group\` plus case/whitespace-normalized title.
6. Identical duplicate observations may collapse only when review annotations agree. All input record IDs and source references must remain in the audit.
7. Different titles in one tender family must remain separate observations but share one final split.
8. Duplicate record IDs must be rejected.
9. Output files must not overwrite input or pre-existing output files.
10. The reconciled CSV must be valid input to the existing evaluator and must not contain a tender group in multiple split/cohort partitions.
11. Every resolution must be reproducible and auditable from input fingerprints, original splits, final split assignments, and preserved source references.
12. Pending rows must remain pending. Reconciliation must never create or infer gold labels.

## Review questions

- Is the holdout-wins algorithm correct for all combinations of source splits and group sizes?
- Does the deduplication key accidentally merge distinct observations, or preserve duplicates that should be treated as the same tender observation?
- Are annotation conflicts handled safely, including reviewed versus pending, adjudicated versus reviewed, different labels, review bases, reviewers, timestamps, and notes?
- Are cohort conflicts and invalid input metadata rejected consistently?
- Can input argument order change the canonical record or output CSV?
- Are source references and non-canonical record IDs preserved in the audit for every collapsed observation?
- Are the JSON audit and summary sufficient to reconstruct why every group was assigned its final split?
- Are the reported counts mathematically sound for duplicates, unique groups, unique observations, conflicting groups, and remapped records?
- Can failures leave partial output artifacts or overwrite any user data?
- Are CSV encoding, blank values, malformed rows, unexpected columns, path collisions, and duplicate inputs handled safely?
- Can the reconciled CSV pass the current evaluator without changing the evaluator's semantics?
- Do the tests cover meaningful boundary cases, not just the happy path?
- Is the documentation honest about what source_group can and cannot prove?

## Required review format

Start with an overall verdict: \`APPROVE\`, \`APPROVE WITH CHANGES\`, or \`REJECT\`.

Then list findings ordered by severity:

- \`P0\`: data loss, silent leakage, or materially false evaluation.
- \`P1\`: important correctness, provenance, or safety defect.
- \`P2\`: edge-case, maintainability, or missing-test issue.
- \`P3\`: minor clarity or documentation improvement.

For every finding include:
- file and function/line range;
- concrete failure scenario;
- why it matters;
- a minimal remediation;
- a regression test that should be added.

Do not report style preferences as correctness defects. Do not assume the existing test suite passed unless CI evidence is available. Do not claim this tool establishes classifier accuracy: its purpose is dataset reconciliation and leakage prevention only.

Finish with:
1. the top three changes required before merge;
2. any additional tests you consider essential;
3. whether the current implementation is safe to use on the two local pending CSVs after the required fixes.

