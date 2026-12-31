"""Conservative procurement opportunity taxonomy derived from tender titles.

This taxonomy supplements, but never rewrites, the road-work classifier.
It captures road-network operations such as corridor protection and axle-load
control that are not necessarily physical road-maintenance works.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re

from maziwa.ingestion.road_classifier import (
    RoadWorkAssessment,
    RoadWorkCategory,
    classify_road_work,
)


class OpportunityType(str, Enum):
    """High-level screening types for road-sector procurement opportunities."""

    ROAD_WORKS = "ROAD_WORKS"
    RELATED_INFRASTRUCTURE = "RELATED_INFRASTRUCTURE"
    POSSIBLE_ROAD_RELEVANCE = "POSSIBLE_ROAD_RELEVANCE"
    ROAD_NETWORK_OPERATIONS = "ROAD_NETWORK_OPERATIONS"
    OTHER = "OTHER"


@dataclass(frozen=True)
class OpportunityTypeAssessment:
    """A title-derived opportunity type that remains subject to review."""

    category: OpportunityType
    reason: str
    review_required: bool

    @property
    def is_candidate(self) -> bool:
        """Whether this title should be retained for road-sector review."""
        return self.category is not OpportunityType.OTHER


_OPERATION_PATTERNS = (
    re.compile(r"\bcorridor[\s-]+protection\b", re.IGNORECASE),
    # Accept the source's observed typo "Axel" as well as "Axle".
    re.compile(
        r"\bax(?:le|el)[\s-]+load[\s-]+"
        r"(?:control|management|monitoring|enforcement)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bweigh[\s-]*bridges?\b|\bweigh[\s-]+stations?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bvehicle[\s-]+overloading[\s-]+"
        r"(?:control|enforcement)\b",
        re.IGNORECASE,
    ),
)


def classify_opportunity_type(
    title: object,
    *,
    road_assessment: RoadWorkAssessment | None = None,
) -> OpportunityTypeAssessment:
    """Classify a tender title without changing its road-work classification.

    Exact operational phrases take precedence. Other categories are mapped
    from the existing road-work classifier so that its reviewed semantics are
    reused rather than duplicated.
    """
    text = str(title or "")
    for pattern in _OPERATION_PATTERNS:
        if pattern.search(text):
            return OpportunityTypeAssessment(
                category=OpportunityType.ROAD_NETWORK_OPERATIONS,
                reason=(
                    "The title explicitly identifies corridor protection, "
                    "axle-load control, weighbridge or vehicle-overload operations."
                ),
                review_required=True,
            )

    assessment = road_assessment or classify_road_work(text)
    mapped = {
        RoadWorkCategory.DIRECT_ROAD_WORK: OpportunityType.ROAD_WORKS,
        RoadWorkCategory.RELATED_INFRASTRUCTURE: (
            OpportunityType.RELATED_INFRASTRUCTURE
        ),
        RoadWorkCategory.POSSIBLE_MATCH: (
            OpportunityType.POSSIBLE_ROAD_RELEVANCE
        ),
        RoadWorkCategory.NOT_ROAD_WORK: OpportunityType.OTHER,
    }[assessment.category]

    return OpportunityTypeAssessment(
        category=mapped,
        reason=assessment.reason,
        review_required=mapped is not OpportunityType.OTHER,
    )
