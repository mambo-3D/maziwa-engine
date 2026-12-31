# Opportunity and geographic enrichment

Maziwa keeps three different questions separate:

1. **Road-work screening:** Does the title describe road work or related infrastructure?
2. **Opportunity type:** Is the procurement a physical road-work opportunity, a related asset, a possible road-sector match, or a road-network operation?
3. **Geographic region:** Does a supported KURA tender-reference code identify a known administrative region?

These are screening fields. They do not replace reading the tender notice, addendum, eligibility schedule or site-visit instructions.

## Road-network operations

The separate \`ROAD_NETWORK_OPERATIONS\` type retains explicit titles for activities such as corridor protection, axle-load control, weighbridges and vehicle-overload control. The pattern accepts the observed source spelling \`Axel Load Control\` as well as \`Axle Load Control\`.

The existing road-work classifier is not changed to force these titles into \`DIRECT_ROAD_WORK\`. For example, \`Package 35 Corridor Protection & Axel Load Control\` remains \`NOT_ROAD_WORK\` in the road-work field while being retained as \`ROAD_NETWORK_OPERATIONS\` in the opportunity-type field.

Other opportunity types are mapped from the existing classifier:

- \`ROAD_WORKS\`
- \`RELATED_INFRASTRUCTURE\`
- \`POSSIBLE_ROAD_RELEVANCE\`
- \`ROAD_NETWORK_OPERATIONS\`
- \`OTHER\`

All non-OTHER opportunity types are title-derived and marked for review. These labels are not proof of procurement scope or eligibility.

## KURA region resolution

The resolver only inspects a reference matching the anchored \`KURA/RMLF/<CODE>/...\` format. It currently recognizes only:

| Reference code | Resolved region |
|---|---|
| \`COR\` | \`COAST\` |
| \`NRB\` | \`NAIROBI\` |

These are the only codes currently supported by the reviewed Maziwa source examples. Other codes in the KURA/RMLF namespace are returned as \`UNSUPPORTED_CODE\` and require review. References outside that namespace are \`NOT_APPLICABLE\`. The resolver never guesses a region from words such as Mombasa in a project title; this prevents a Nairobi-region tender for Old Mombasa Road from being misclassified as Coast.

Do not add new region codes until their meaning has been checked against an authoritative KURA source. This resolver identifies a KURA administrative region, not necessarily the project county or exact worksite.

## Addendum field

CSV exports preserve the source's raw \`addendum_added\` indicator. A value such as \`1\` means the source workbook marked an addendum as added. It does **not** prove that Maziwa has acquired, preserved, read or verified the addendum document. The document itself must be obtained and checked before an amendment is reported as confirmed.

## Evidence and customer reporting

- \`evidence_integrity_status=VERIFIED\` means the preserved source bytes match their recorded hash and size. It does not independently confirm the source portal's current state.
- \`SINGLE_OBSERVATION\` means only one observation is stored for that tender identity; no historical change can be established from that observation alone.
- An opportunity must not be described as currently open until its current official deadline and relevant addenda have been checked.
- NCA class, reservation eligibility, mandatory site visits, submission method and other qualification rules must come from the actual tender notice or official schedule, not a title classifier.
- Maziwa reports coverage from the sources actually acquired. It does not claim comprehensive coverage of all Kenyan tenders.
