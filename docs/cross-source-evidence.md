# Cross-source tender evidence links

Maziwa schema V6 separates two relationships:

- \`acquisition_sightings\` connects an acquisition to tender observations extracted from that same source file.
- \`sighting_evidence_links\` connects an existing tender observation to a supporting document acquired separately.

This distinction allows a tender observation from an Excel workbook to be supported by a separately downloaded procurement notice, addendum or bidding document. It does not create an artificial tender observation from a PDF.

## Evidence roles

- \`TENDER_NOTICE\`: published tender notice.
- \`ADDENDUM\`: addendum or amendment document.
- \`BIDDING_DOCUMENT\`: detailed bidding document.
- \`OCR_DERIVATIVE\`: machine-extracted text derived from another evidence object.
- \`OTHER\`: other supporting source material.

Every link records its basis, optional note and timestamp. Links are append-only, fingerprinted by the V6 record-integrity ledger, and protected by foreign keys. The source acquisition and tender sighting may have different source IDs by design.

## Register a supporting document

Use \`preserve_tender_document.py\`:

\`\`\`bash
python preserve_tender_document.py \\
  --source data/source-documents/kura-rmlf-tender-notice-2026-2027.pdf \\
  --database data/maziwa-v6.db \\
  --evidence-root data/evidence \\
  --tender-ref KURA/RMLF/COR/197/2026-2027 \\
  --acquisition-key kura-rmlf-notice-cor197-20261231 \\
  --evidence-role TENDER_NOTICE \\
  --source-url https://tenders.go.ke/storage/Documents/1796791194401-tender-notice.pdf \\
  --link-basis "Exact tender reference appears on page 28 and matches one workbook observation." \\
  --link-note "Page 28 OCR is machine-derived; inspect the original page before treating transcribed fields as fully verified."
\`\`\`

The database path must point to a V6 database. V5 databases are upgraded transactionally by the registration function. Back up a working database before the first upgrade.

The tender reference must match exactly one existing sighting. If it is missing or ambiguous, the operation fails instead of guessing. The original document is preserved before database registration; if the database step fails, the preserved object remains available for a safe retry and may appear as an unregistered-object warning until registered.

## Interpretation

A linked notice proves that the document is associated with the tender observation; it does not prove that every OCR field is correct, that an addendum was included, or that an opportunity remains open. Extracted text is a derivative artifact and must not be treated as the original source.
