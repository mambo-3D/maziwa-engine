# Tender page review records

A review record is a separate, machine-readable transcription checked against a preserved source page. It must never replace or modify the original PDF or its OCR derivative.

## Review rules

1. Preserve the original source document and record its SHA-256.
2. Preserve the OCR derivative unchanged and record its SHA-256 and extraction method.
3. Put source-checked corrections in a separate JSON review record.
4. Keep every value tied to the page that visibly supports it.
5. Record missing fields as missing. Do not infer a tender closing date from a site-visit date.
6. Distinguish byte integrity from text correctness and procurement eligibility.
7. Keep AI-assisted review separate from human approval and official clarification.

## Review status

- `AI_ASSISTED_VISUAL_REVIEW_COMPLETE`: the page image was visually checked against the supplied OCR text.
- `PENDING_HUMAN_APPROVAL`: a responsible human has not yet approved the review record.

These statuses do not mean KURA has confirmed the interpretation, or that a bidder satisfies the tender conditions.

## Current example

[`kura-cor197-page-28.json`](kura-cor197-page-28.json) records the page 28 entry for `KURA/RMLF/COR/197/2026-2027`, row 174.

The original PDF and OCR hashes in that record identify the exact evidence objects already preserved locally. The transcription records the scan's spelling, `Axel`, and corrects the OCR misread `Sor` to `5 or 6`. It also records the road-length dash omitted by OCR.

The page lists a mandatory site visit on 14 December 2026 at 10:00 a.m. It does **not** establish the tender closing date. Do not use the site-visit date as a substitute.

## Current implementation boundary

These JSON files are version-controlled review sidecars. V6 currently stores source files, acquisitions, tender sightings and supporting-evidence links; it does not yet have a dedicated review-record table, approval workflow, or report fields for reviewed transcriptions. Do not describe a sidecar as a database-approved review until that workflow exists.

A future general implementation should introduce a first-class reviewed-transcription record with append-only revisions, reviewer identity, approval state, field-level source references, and report integration. Until then, keep the sidecar separate from raw evidence and do not overwrite extracted values in the original source observation.
