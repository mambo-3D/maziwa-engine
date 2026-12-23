# Maziwa Intelligence Engine

Private research and development project for business event intelligence.

## Purpose

Transform authorized source documents into structured,
traceable and verifiable business intelligence.

## Core pipeline

1. Ingestion
2. Evidence preservation
3. Extraction
4. Verification
5. Reporting

## Core principle

Preserve original evidence before processing it.

Extracted information must never overwrite original evidence.

## Development status

Early prototype using fictional demonstration documents.

## Data boundaries

- Never commit customer records.
- Never commit confidential source documents.
- Never commit credentials or API keys.
- Preserve original evidence separately from extracted data.
- Verify evidence integrity using SHA-256.

## Technology

- Python
- SQLite
- Git
- SHA-256
