"""Conservative region resolution for KURA RMLF tender references.

Only explicitly supported reference codes are resolved. Project-title words
are never used as a substitute for a regional reference code.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class KuraRegion(str, Enum):
    """KURA administrative regions currently supported by this resolver."""

    COAST = "COAST"
    NAIROBI = "NAIROBI"


@dataclass(frozen=True)
class KuraRegionResolution:
    """A transparent result from parsing a KURA RMLF tender reference."""

    region: KuraRegion | None
    status: str
    basis: str
    reference_code: str | None
    review_required: bool


# COR and NRB are the only codes currently mapped from reviewed source
# examples. Add new codes only after checking an authoritative KURA source.
_KURA_RMLF_REFERENCE = re.compile(
    r"^\s*KURA\s*/\s*RMLF\s*/\s*(?P<code>[A-Z0-9]+)\s*/",
    flags=re.IGNORECASE,
)
_SUPPORTED_CODES = {
    "COR": KuraRegion.COAST,
    "NRB": KuraRegion.NAIROBI,
}


def resolve_kura_region(tender_reference: object) -> KuraRegionResolution:
    """Resolve known KURA RMLF region codes without guessing from a title.

    Returns NOT_APPLICABLE for references outside the exact KURA/RMLF
    namespace. An unrecognized code inside that namespace is returned as
    UNSUPPORTED_CODE and requires review rather than being guessed.
    """
    reference = str(tender_reference or "").strip()
    match = _KURA_RMLF_REFERENCE.match(reference)
    if match is None:
        return KuraRegionResolution(
            region=None,
            status="NOT_APPLICABLE",
            basis="NO_SUPPORTED_KURA_RMLF_REFERENCE",
            reference_code=None,
            review_required=False,
        )

    code = match.group("code").upper()
    region = _SUPPORTED_CODES.get(code)
    if region is None:
        return KuraRegionResolution(
            region=None,
            status="UNSUPPORTED_CODE",
            basis="UNSUPPORTED_KURA_RMLF_REFERENCE_CODE",
            reference_code=code,
            review_required=True,
        )

    return KuraRegionResolution(
        region=region,
        status="RESOLVED",
        basis="KURA_RMLF_REFERENCE_CODE",
        reference_code=code,
        review_required=False,
    )
