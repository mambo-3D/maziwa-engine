"""Shared normalization for title-only dataset split boundaries."""

from __future__ import annotations

import unicodedata


def normalize_title_for_split_link(value: str) -> str:
    """NFKC/casefold a title and convert Unicode punctuation to spaces.

    This key is only for split assignment. Never use it to deduplicate
    procurement observations.
    """
    normalized = unicodedata.normalize("NFKC", value).casefold()
    separated = "".join(
        " " if unicodedata.category(char).startswith("P") else char
        for char in normalized
    )
    return " ".join(separated.split())
