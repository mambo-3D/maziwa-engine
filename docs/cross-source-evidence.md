# Cross-source tender evidence links

Maziwa schema V6 separates two relationships:

- `acquisition_sightings` connects an acquisition to tender observations extracted from that same source file.
- `sighting_evidence_links` connects an existing tender observation to a supporting document acquired separately.

This distinction allows a tender observation from an Excel workbook to be supported by a separately downloaded procurement notice, addendum or bidding document. It does not create an artificial tender observation from a PDF.

## Evidence roles

- `TENDER_NOTICE`: published tender notice.
- `ADDENDUM`: addendum or amendment document.
- `BIDDING_DOCUMENT`: detailed bidding document.
- `OCR_DERIVATIVE`: machine-extracted text derived from another evidence object.
- `OTHER`: other supporting source material.

Every link records its basis, optional note and timestamp. Links are append-only, fingerprinted by the V6 record-integrity ledger, and protected by foreign keys. The source acquisition and tender sighting may have different source IDs by design.

## Register a supporting document

Use `preserve_tender_document.py`:

```bash
python preserve_tender_document.py \
  --source data/source-documents/kura-rmlf-tender-notice-2026-2027.pdf \
  --database data/maziwa-v6.db \
  --evidence-root data/evidence \
  --tender-ref KURA/RMLF/COR/197/2026-2027 \
  --acquisition-key kura-rmlf-notice-cor197-20261231 \
  --evidence-role TENDER_NOTICE \
  --source-url https://tenders.go.ke/storage/Documents/1796791194401-tender-notice.pdf \
  --link-basis "Exact tender reference appears on page 28 and matches one workbook observation." \
  --link-note "Page 28 OCR is machine-derived; inspect the original page before treating transcribed fields as fully verified."
```

The database path must point to a V6 database. V5 databases are upgraded transactionally by the registration function. Back up a working database before the first upgrade.

The tender reference must match exactly one existing sighting. If it is missing or ambiguous, the operation fails instead of guessing. The original document is preserved before database registration; if the database step fails, the preserved object remains available for a safe retry and may appear as an unregistered-object warning until registered.

## Search and CSV reporting

Tender search results include a `supporting_evidence` list for each observation. Every item contains the evidence role, source filename and URL, SHA-256, byte size, acquisition metadata, link basis and note, and an independent `evidence_integrity_status`.

CSV reports expose three fields:

- `supporting_evidence_count`: number of linked supporting documents.
- `supporting_evidence_integrity_status`: `NONE`, `NOT_CHECKED`, `VERIFIED` or `ISSUES`.
- `supporting_evidence_json`: compact JSON array retaining each document's details.

When `--evidence-root` is supplied, each linked document is checked against its recorded SHA-256 and byte size. Missing, corrupt, unreadable or invalid paths are flagged. If supporting evidence is linked but not checked or has an integrity issue, `human_review_required` is set. This verifies stored bytes, not the correctness of OCR or the legal meaning of the document.

## Source-checked transcription records

When OCR contains recognition errors, do not edit the preserved OCR file. Create a separate review record that keeps the original PDF hash, OCR hash, page number, extraction method, corrected field values and field-level comparison notes.

The example in [review records](review-records/README.md) covers KURA row 174 for `KURA/RMLF/COR/197/2026-2027`. It records the scan's spelling, `Axel`, and the OCR correction from `Sor` to `5 or 6`. It also records the road-length dash that OCR omitted.

That JSON is currently a version-controlled sidecar, not a first-class V6 database record. V6 does not yet provide a reviewed-transcription table, approval workflow or report fields for these corrections. Its review status is AI-assisted and human approval is pending. Do not present the sidecar as an approved procurement decision.

## Interpretation

A linked notice proves that the document is associated with the tender observation; it does not prove that every OCR field is correct, that an addendum was included, or that an opportunity remains open. Extracted text is a derivative artifact and must not be treated as the original source.
