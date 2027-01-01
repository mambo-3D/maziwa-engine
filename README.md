# Maziwa Intelligence Engine

Public research and development project for business event intelligence.

## Purpose

Transform authorized source documents into structured, traceable and verifiable business intelligence.

## Core pipeline

1. Authorized source acquisition
2. Evidence preservation
3. Extraction
4. Verification and provenance
5. Search and reporting

## Core principles

- Preserve original evidence before processing it.
- Extracted information never overwrites original evidence.
- Treat each tender appearance as a historical observation.
- Keep source fingerprints and acquisition provenance attached to results.
- Do not represent inferred historical acquisition groups as proven facts.

## Current capabilities

- SHA-256 content-addressed evidence preservation.
- SQLite V6 append-only evidence, acquisition and tender-sighting storage with historical record fingerprints.
- Legacy V0-to-V6 migration with transactional rollback, evidence verification and record fingerprinting.
- Excel candidate extraction from preserved workbooks.
- Read-only V6 tender search by text, procuring entity, category and closing date.
- Search results include source SHA-256 and acquisition history metadata.

## Search example

```python
from pathlib import Path
from maziwa.reporting.search import search_tenders

results = search_tenders(
    Path("data/maziwa.db"),
    query="road rehabilitation",
    procurement_category="Works",
    limit=25,
)

for tender in results:
    print(tender["tender_ref"], tender["title"])
    print("Evidence SHA-256:", tender["source_sha256"])
    print("Acquisitions:", tender["acquisition_count"])
```

Search requires a V6 database and opens it in SQLite read-only mode. When
`evidence_root` is supplied, each unique evidence object referenced by the
returned rows is checked against its stored SHA-256 and byte size. Without it,
results are labelled `NOT_CHECKED` and require human review. The report CLI
defaults to `--evidence-root evidence` and includes
`evidence_integrity_status` in CSV. Missing, corrupt, unreadable, or invalid
paths are flagged rather than silently presented as verified. This checks the
source bytes, not historical database-row authenticity.


## Open-tender report

Use the dedicated open-tender search when the question is which opportunities are still open. It filters expired tenders before pagination, orders valid deadlines soonest first, and includes records with missing or unrecognised dates separately as `UNKNOWN` rather than presenting them as open.

The report requires an explicit `--as-of` date. The closing date is treated at calendar-day precision, so a tender closing on the selected date remains in the report for that day. Unknown deadlines appear after dated open opportunities and require manual verification. When chronology is unresolved and at least one competing observation is open or unknown, the report includes the complete competing set; an expired sibling is labelled `EXPIRED` so the deadline conflict is visible rather than hidden.

```bash
python report_tenders.py \
  --database data/maziwa-v6.sqlite3 \
  --open-tenders \
  --as-of 2027-01-15 \
  --output reports/open-tenders.csv
```

The CSV includes the source filename, source URL (when recorded), worksheet row, source SHA-256, and an `OPEN` or `UNKNOWN` status for ordinary results. For an unresolved chronology group with an open or unknown candidate, competing rows are all included and each deadline is classified; this can include an `EXPIRED` row that conflicts with an apparently open version. CSV text that could be interpreted as a spreadsheet formula is prefixed so it is treated as text.


## Observation chronology and persistent deadline alerts

The V4 chronology model separates three timestamps:
- `source_published_at_utc`: when the exact source artifact was published or became effective, when the official source provides that information.
- `source_retrieved_at_utc`: when Maziwa retrieved the artifact.
- `ingested_at_utc`: when Maziwa stored the acquisition locally.

Chronology uses source publication first, retrieval second, and the tender row's `published_at` only as a weaker fallback. Local database insertion time is never used to claim that an amendment is newer. When the available dates tie, are missing, or use mixed bases, search returns `chronology_status` values such as `AMBIGUOUS`, `UNVERIFIED` or `MIXED_BASIS`. An imported archive without its original publication date cannot be reliably ordered from the import time alone; supply the source publication timestamp when it is known.

The importer accepts the source artifact's publication/effective timestamp separately:

```bash
python import_tenders.py \
  --source archived-notice.xlsx \
  --database data/maziwa.db \
  --acquisition-key archived-notice-2027-01-10 \
  --source-published-at 2027-01-10T08:00:00+00:00 \
  --retrieved-at 2027-01-25T12:00:00+00:00
```

When a deadline change is detected on a reliably ordered observation sequence, search returns a stable `deadline_alert_event_key` and `deadline_alert_pending`. Reacquiring unchanged source content does not clear the alert. The `chronology_basis_confidence` field describes only the timestamp basis (publication, retrieval, or tender-row date); it is not a score of source authenticity or overall evidence quality. Review decisions are appended to `deadline_alert_reviews`; the log is protected against updates and deletes.

Acknowledge an alert after checking its preserved evidence:

```bash
python review_deadline_alert.py \
  --database data/maziwa.db \
  --event-key <sha256-from-search-result> \
  --status acknowledged \
  --reviewer reviewer-01 \
  --note "Verified against the official source"
```

Use `--status dismissed` for a false positive or `--status reopened` to return a reviewed alert to the pending queue. Each action remains in the review history.

## Development and validation

Install development dependencies:

```bash
python -m pip install -e ".[dev]"
pytest -q
```

Use disposable databases for migration and integration tests. Never run experimental migrations against the production database without a verified backup and a separate rehearsal.

## Data boundaries

- Never commit customer records.
- Never commit confidential source documents.
- Never commit credentials or API keys.
- Use only sources you are authorized to access.
- Preserve original evidence separately from extracted data.
- Verify evidence integrity using SHA-256.

## Technology

- Python 3.11+
- SQLite
- openpyxl
- pytest
- Git

## Local end-to-end V6 ingestion

The local ingestion function connects preservation, Excel extraction, and V6 storage:

```python
from pathlib import Path
from maziwa.pipeline import ingest_excel_workbook

result = ingest_excel_workbook(
    Path("authorized-source.xlsx"),
    evidence_root=Path("data/evidence"),
    database_path=Path("data/maziwa.db"),
    acquisition_key="agency-feed-2026-12-26-run-001",
    source_url="https://agency.example/source.xlsx",
    source_retrieved_at_utc="2026-12-26T08:00:00+00:00",
    source_published_at_utc="2026-12-25T16:00:00+00:00",
    source_terms_url="https://agency.example/terms",
)

print("SHA-256:", result.evidence.sha256)
print("Candidates:", result.candidates_found)
print("New sightings:", result.sightings_inserted)
```

This function processes an already-authorized local file; it does not download data.
The evidence copy is verified before extraction, and extraction reads that preserved
copy rather than the original. By default, the complete worksheet is scanned; pass
a positive `limit` only when you deliberately want to cap candidate extraction.
Use the same acquisition key only for a retry of the same event. Use a new key for
a genuinely new acquisition, even if the bytes are identical. A failed extraction
or database write can leave a verified evidence object behind; that is intentional
and safe to retry.

### Command-line import

The root-level `import_tenders.py` command uses the same V6 pipeline. It no longer
writes to the legacy `tender_candidates` table.

```bash
python import_tenders.py \
  --source apiactive-tenders.xlsx \
  --database data/maziwa.db \
  --evidence-root evidence \
  --acquisition-key agency-feed-2026-12-26-run-001
```

The acquisition key is required. Reuse it only when retrying the same acquisition;
supply a new key for a genuinely new acquisition. The importer scans the full
worksheet by default. An optional `--limit 25` caps the number of candidates.

The importer can initialize a fresh V6 database or write to an already verified V6 database.
It deliberately refuses to write into a V0 database that still contains the legacy
`tender_candidates` table. If you have a legacy database, complete the separate
backup-and-rehearsal migration process first; do not bypass that guard.

The example paths above are illustrative. Use a disposable database while testing.

## Disposable legacy migration rehearsal

Before migrating any real legacy database, rehearse against a SQLite-consistent
backup. The rehearsal command creates a new copy, migrates only that copy, checks
the migrated counts and integrity, verifies that a second migration is rejected,
and confirms the original database still has its V0 schema and legacy rows.

Example:

```bash
python scripts/rehearse_legacy_migration.py \
  --database data/maziwa.db \
  --evidence-root data/evidence \
  --work-dir data/rehearsals
```

The command refuses to overwrite an existing rehearsal copy. Choose a work
directory with enough free disk space. Keep the original database and evidence
directory backed up independently. Do not run the migration function directly
against a production database.

The rehearsal copy is retained for inspection at the path printed in the JSON
summary. Review its migrated counts, foreign-key/integrity results, source
fingerprints, and legacy review metadata before considering a release.


## Latest tender observations and amendment signals

Tender sightings are append-only: a later workbook never overwrites an earlier
observation. The default `search_tenders()` result now shows the latest observed
version for each tender reference and procuring entity. When its closing date
differs from the preceding observation, the result includes:

- `previous_close_at`: the preceding observed closing date.
- `deadline_changed`: `1` when the closing date changed, otherwise `0`.
- `is_latest`: `1` for a reliably ordered latest observation, `0` for a historical observation, and `NULL` when chronology is unresolved.
- `latest_status`: `LATEST`, `HISTORICAL`, or `UNRESOLVED`.
- `source_sha256` and acquisition metadata for evidence traceability.

Example:

```python
from pathlib import Path
from maziwa.reporting.search import search_tenders

latest = search_tenders(
    Path("data/maziwa.db"),
    query="road rehabilitation",
)

for tender in latest:
    if tender["deadline_changed"]:
        print(
            "DEADLINE CHANGE — human review required:",
            tender["tender_ref"],
            tender["previous_close_at"],
            "->",
            tender["close_at"],
        )
```

To inspect every preserved version, including earlier deadlines, set
`include_history=True`. When any chronology tie exists in a tender's history,
or timestamp bases are mixed or unavailable, the default search returns every
competing observation and marks `latest_status='UNRESOLVED'`; it does not pick
a winner using a database row ID. A detected change is a review signal, not proof
of an official addendum; a human must verify the underlying source documents.


## Exporting procurement reports

Search results can be exported as CSV without changing the V6 evidence database.
The report includes source fingerprints, acquisition counts, the latest closing
date, the previous observed closing date, evidence-integrity status, and a
human-review flag for deadline conflicts or evidence that is not verified.

Write a report to a new file (existing files are never overwritten):

```bash
python report_tenders.py \
  --database data/maziwa-v3.sqlite3 \
  --query "road rehabilitation" \
  --category Works \
  --output reports/road-procurement.csv
```

Use `--include-history` to include earlier observations. Omit `--output` or
use `--output -` to write CSV to standard output. Create the destination
directory first. Review deadline-change signals against the preserved source
documents before treating them as confirmed amendments.


## V6 historical record integrity

V6 fingerprints every durable record in the evidence model: source files,
acquisitions, tender sightings, acquisition-to-sighting links, migrated legacy
metadata and deadline-review events. Each fingerprint is appended to
`record_integrity`, which forms a SHA-256 chain. The audit recomputes record
hashes, detects missing or orphaned fingerprints, and verifies chain order and
entry hashes.

Integrity origins distinguish how a record entered the ledger:

- `BASELINE`: an existing V4 record fingerprinted during the V4-to-V6 upgrade.
  This detects changes after the baseline; it cannot prove that the record was
  historically untouched before the upgrade.
- `LIVE`: a record fingerprinted in the same transaction as a normal V6
  application write.
- `MIGRATED`: a record created by the controlled V0-to-V6 migration.

Run the read-only audit:

```bash
python audit_evidence.py \
  --database data/maziwa.db \
  --evidence-root evidence
```

The audit reports source-byte integrity and database-record integrity
separately. It never repairs or deletes records. If an application write
succeeds but its fingerprint cannot be appended, the transaction rolls back.

### Detached integrity checkpoints

The ledger is stored inside the SQLite database. By itself, it is not an
independent trust anchor against someone who can rewrite both the records and
the ledger. Export a checkpoint and store it separately, ideally under
independent write permissions or in a separately controlled retention system:

```bash
python export_record_integrity_checkpoint.py \
  --database data/maziwa.db \
  --output checkpoints/maziwa-2026-12-30.json
```

The exporter refuses to overwrite an existing checkpoint. Verify the database
against a previously exported checkpoint:

```bash
python audit_evidence.py \
  --database data/maziwa.db \
  --evidence-root evidence \
  --checkpoint checkpoints/maziwa-2026-12-30.json
```

A checkpoint anchors a chain prefix, so later valid ledger entries can be
appended without invalidating the older checkpoint. The JSON checkpoint
contains a checksum but is not digitally signed. Its protection depends on
keeping it genuinely separate from the database and preventing unauthorized
replacement. A person able to replace both files can replace both histories.


## Road-work title classification

Excel candidate extraction uses a transparent, rules-based title classifier.
It returns four screening labels:

- `DIRECT_ROAD_WORK`: a road asset is closely associated with a road-work action.
- `RELATED_INFRASTRUCTURE`: bridge, culvert, drainage or similar works that need contextual review.
- `POSSIBLE_MATCH`: a road reference and an activity are present, but their relationship is unclear.
- `NOT_ROAD_WORK`: unrelated titles, including facilities that mention a road only as a nearby location.

The first three labels are retained by `read_road_tender_candidates()`, with
`road_work_classification` and `road_work_reason` added to each candidate.
Search results and CSV exports derive the same fields from the stored title and
mark the basis as `TITLE_ONLY`; `road_work_review_required` remains separate
from evidence-integrity and deadline-review flags. This avoids a schema migration
and does not treat a derived label as part of the preserved source observation.

These are screening results only: a matching title does not establish that the
tender is a road project, and a non-match does not prove that the source contains
no relevant opportunity.

The synthetic labelled regression set is in
`tests/fixtures/road_classification_cases.json`. It covers common road terms,
the `Rd` abbreviation, gravelling variants, bridges, culverts, drainage,
incidental location references and obvious non-road works. It is a rule test
set, not a statistically representative sample. Expand it with reviewed,
lawfully obtained real-world titles before making completeness claims.

## Opportunity and geographic enrichment

Maziwa keeps road-work screening, road-network opportunity type, and KURA reference-based geographic resolution separate. See [Opportunity and geographic enrichment](docs/opportunity-enrichment.md) for supported classifications, limitations, and review requirements.


## Cross-source supporting evidence

Schema V6 adds append-only \`sighting_evidence_links\`. This lets a separately acquired tender notice, addendum, bidding document or OCR derivative support an existing tender observation without fabricating a tender sighting from the supporting file.

See [Cross-source tender evidence links](docs/cross-source-evidence.md). The \`preserve_tender_document.py\` command preserves the original bytes, registers the acquisition and links it to exactly one existing tender reference. Ambiguous or missing tender references fail closed.

## Source-checked transcription records

When OCR needs correction, keep the original OCR derivative unchanged and record corrected values in a separate review sidecar. See [Tender page review records](docs/review-records/README.md) and the [KURA COR/197 page 28 example](docs/review-records/kura-cor197-page-28.json).

The example is AI-assisted and awaits human approval. These review sidecars are documentation artifacts; V6 does not yet persist them as first-class review records or expose them in tender CSV reports.
