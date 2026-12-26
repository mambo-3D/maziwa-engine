# Maziwa Intelligence Engine

Private research and development project for business event intelligence.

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
- SQLite V3 append-only evidence, acquisition and tender-sighting storage.
- Legacy V0-to-V3 migration with transactional rollback and evidence verification.
- Excel candidate extraction from preserved workbooks.
- Read-only V3 tender search by text, procuring entity, category and closing date.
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

Search requires a V3 database and opens it in SQLite read-only mode.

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
