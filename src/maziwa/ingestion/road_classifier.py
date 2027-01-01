"""
Conservative title classifier for county road-procurement discovery.

This is a transparent screening rule set, not a claim that a tender is relevant.
Every returned candidate remains subject to source and human review.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class RoadWorkCategory(str, Enum):
    DIRECT_ROAD_WORK = "DIRECT_ROAD_WORK"
    RELATED_INFRASTRUCTURE = "RELATED_INFRASTRUCTURE"
    POSSIBLE_MATCH = "POSSIBLE_MATCH"
    NOT_ROAD_WORK = "NOT_ROAD_WORK"


@dataclass(frozen=True)
class RoadWorkAssessment:
    category: RoadWorkCategory
    reason: str

    @property
    def is_candidate(self) -> bool:
        """Whether the title should be retained for procurement review."""
        return self.category is not RoadWorkCategory.NOT_ROAD_WORK


# Accept common road references and the short Kenyan-style "Rd"/"Rds" form.
_ROAD_ASSET = (
    r"(?:\broads?\b|\brds?(?=\.?(?:\s|$|[,;:]))|"
    r"\broadways?\b|\bhighways?\b|\bstreets?\b|\bcarriageways?\b)"
)

# Actions which describe physical work on a road asset.
_ROAD_ACTION = (
    r"construct(?:ion|ed|ing)?|"
    r"rehabilitat(?:e|ed|ing|ion)|"
    r"maint(?:ain(?:ed|ing)?|enance)|"
    r"repair(?:s|ed|ing)?|"
    r"grad(?:e|ed|ing)|"
    r"re-?gravel{1,2}ing|gravel{1,2}ing|"
    r"upgrad(?:e|es|ed|ing)|"
    r"improv(?:e|ed|ing|ement|ements)|"
    r"reseal(?:ed|ing)?|"
    r"resurf(?:ace|aced|acing)|"
    r"tarmac(?:k(?:ed|ing))?|"
    r"pav(?:e|ed|ing|ement)|"
    r"asphalt(?:ing)?|bitumen(?:ing)?|"
    r"patch(?:es|ed|ing)?|"
    r"widen(?:ed|ing)?|"
    r"seal(?:ed|ing)?|"
    r"duall(?:ing)?|"
    r"open(?:ed|ing)|"
    r"clear(?:ed|ing)|"
    r"blading"
)

_GENERAL_WORK_ACTION = re.compile(
    r"\b(?:construct(?:ion|ed|ing)?|build(?:ing)?|"
    r"rehabilitat(?:e|ed|ing|ion)|maint(?:ain(?:ed|ing)?|enance)|"
    r"repair(?:s|ed|ing)?|replace(?:ment|d|ing)?|"
    r"install(?:ation|ed|ing)?|improv(?:e|ed|ing|ement|ements)|"
    r"upgrad(?:e|es|ed|ing)|desilt(?:ing|ed)?|dredg(?:e|ed|ing)|"
    r"protect(?:ion|ed|ing)?|excavat(?:e|ed|ion|ing)|"
    r"clear(?:ance|ed|ing)|works?)\b",
    flags=re.IGNORECASE,
)

_ROAD_ASSET_RE = re.compile(_ROAD_ASSET, flags=re.IGNORECASE)
_ROAD_WORK_ACTION_RE = re.compile(rf"\b(?:{_ROAD_ACTION})\b", flags=re.IGNORECASE)

# The action and road asset must be close enough to indicate a likely relation.
# Four intervening words catch "construction of the new access road".
# Incidental facility-location references are handled separately below.
_ACTION_TO_ROAD_RE = re.compile(
    rf"\b(?:{_ROAD_ACTION})\b(?:[\s,;:/-]+[\w'-]+){{0,4}}"
    rf"[\s,;:/-]+{_ROAD_ASSET}",
    flags=re.IGNORECASE,
)
_ROAD_TO_ACTION_RE = re.compile(
    rf"{_ROAD_ASSET}(?:[\s,;:/-]+[\w'-]+){{0,3}}"
    rf"[\s,;:/-]+\b(?:{_ROAD_ACTION})\b",
    flags=re.IGNORECASE,
)
_ROAD_WORKS_RE = re.compile(r"\broad\s*works?\b|\broadworks?\b", re.IGNORECASE)

_RELATED_ASSET_RE = re.compile(
    r"\b(?:bridges?|footbridges?|culverts?|causeways?|drifts?|"
    r"drainage|side drains?|storm\s*water|stormwater|"
    r"gabions?|retaining walls?)\b",
    flags=re.IGNORECASE,
)

# These patterns identify a non-road facility described as being near a road.
# They prevent a road used only as a location reference from becoming a match.
_NON_ROAD_FACILITY_RE = (
    r"\b(?:classrooms?|school buildings?|schools?|offices?|headquarters|"
    r"hospitals?|dispensaries?|clinics?|markets?|market stalls?|"
    r"staff houses?|houses?|housing units?|water tanks?|boreholes?|"
    r"administration blocks?|toilets?|latrines?|fences?)\b"
)
_LOCATION_WORD_RE = r"\b(?:near|along|beside|adjacent to|next to|opposite|off|close to|by|at|on|within|in the vicinity of)\b"
_INCIDENTAL_ROAD_REFERENCE_RE = re.compile(
    rf"(?:{_NON_ROAD_FACILITY_RE}).*?(?:{_LOCATION_WORD_RE}).*?(?:{_ROAD_ASSET})"
    rf"|(?:{_LOCATION_WORD_RE}).*?(?:{_ROAD_ASSET}).*?(?:{_NON_ROAD_FACILITY_RE})",
    flags=re.IGNORECASE,
)

_SERVICE_OR_SUPPORT_RE = re.compile(
    r"\b(?:supply|delivery|provision|consultancy|supervision|design|"
    r"feasibility|survey|audit|hire|leasing|transport|environmental|"
    r"social safeguards?)\b",
    flags=re.IGNORECASE,
)


def classify_road_work(title: object) -> RoadWorkAssessment:
    """
    Classify a tender title into a conservative road-work screening category.

    DIRECT_ROAD_WORK:
        A road asset and a nearby road-specific physical-work action are present.

    RELATED_INFRASTRUCTURE:
        A bridge, culvert, drainage or similar infrastructure asset is paired
        with a works action. Human review must establish its procurement context.

    POSSIBLE_MATCH:
        A road reference appears with a works or support activity, but the title
        does not establish a direct road-work relationship.

    NOT_ROAD_WORK:
        No useful road/infrastructure signal exists, or the road is only a
        location reference for another facility.
    """

    text = str(title or "").casefold()
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return RoadWorkAssessment(
            RoadWorkCategory.NOT_ROAD_WORK,
            "The tender title is empty.",
        )

    has_road = _ROAD_ASSET_RE.search(text) is not None
    has_road_action = _ROAD_WORK_ACTION_RE.search(text) is not None
    direct_road_context = (
        _ACTION_TO_ROAD_RE.search(text) is not None
        or _ROAD_TO_ACTION_RE.search(text) is not None
        or _ROAD_WORKS_RE.search(text) is not None
    )

    incidental_location = (
        _INCIDENTAL_ROAD_REFERENCE_RE.search(text) is not None
    )
    # A non-road facility near a road is an incidental location reference.
    # Do not let a generic action before that phrase (for example, "construction
    # of a classroom near the main road") override the location-only signal.
    # An explicit road-to-action phrase such as "road rehabilitation" remains
    # eligible because the road itself is the object of the work.
    explicit_road_action = (
        _ROAD_TO_ACTION_RE.search(text) is not None
        or _ROAD_WORKS_RE.search(text) is not None
    )
    if incidental_location and not explicit_road_action:
        return RoadWorkAssessment(
            RoadWorkCategory.NOT_ROAD_WORK,
            "The road is used as a location reference for another facility.",
        )

    has_related_asset = _RELATED_ASSET_RE.search(text) is not None
    has_general_action = _GENERAL_WORK_ACTION.search(text) is not None

    if has_related_asset and has_general_action:
        return RoadWorkAssessment(
            RoadWorkCategory.RELATED_INFRASTRUCTURE,
            "A bridge, culvert, drainage or related asset is paired with a works action.",
        )

    if has_road and has_road_action and direct_road_context:
        return RoadWorkAssessment(
            RoadWorkCategory.DIRECT_ROAD_WORK,
            "A road asset is closely associated with a road-specific works action.",
        )

    if has_road and (
        has_general_action or _SERVICE_OR_SUPPORT_RE.search(text) is not None
    ):
        return RoadWorkAssessment(
            RoadWorkCategory.POSSIBLE_MATCH,
            "A road reference and an activity are present, but their relationship needs review.",
        )

    return RoadWorkAssessment(
        RoadWorkCategory.NOT_ROAD_WORK,
        "No qualifying road-work or related-infrastructure signal was found.",
    )
