"""scrapers/v2/filters.py — Search keyword visibility filter (legacy rules)

Since 2026-12-16 the library no longer restricts work categories: homepage
sync keeps every work (VR, co-star/omnibus/gravure) subject to the >=1080p
magnet policy, cover requirement and attribution check. These helpers still
back the search keyword filter (backend/routers/search.py), so remote keyword
results hide VR/multi-star/omnibus noise. The old cleanup scripts are
disabled (they refuse to run).

Hidden categories for search keyword results:
- VR works (【VR】/[VR] in the title, or a VR resolution tag like [8KVR])
- Multi-star (共演/omnibus) works: ijavtorrent card actress-link count > 1,
  共演/オムニバス keywords, cast-list titles, or a title mentioning another
  rostered star

Recall is intentionally conservative — a false positive drops a legit solo
work from keyword search, so the rules only fire on strong signals.
"""

from __future__ import annotations

import re

import xstream_core

from scrapers.v2.schemas import VideoItem

VR_TITLE_RE = re.compile(r"(【VR】|\[VR\])", re.IGNORECASE)
# VR-only label prefixes: the code itself is the signal for legacy rows whose
# title/resolution are blank (e.g. "sivr-310" stored with title="sivr-310").
VR_CODE_RE = re.compile(
    r"^(SIVR|KAVR|DSVR|FAVR|PXVR|AJVR|MDVR|SAVR|TMAVR|VRKM|IPVR|KIWVR|NHVR"
    r"|PRVR|BIBIVR|CRVR|URVRSP|EBVR|HNVR)[-0-9]",
    re.IGNORECASE,
)
MULTI_KEYWORD_RE = re.compile(r"共演|オムニバス")

# Latin cast list: two or more comma-separated "First Last" names.
_LATIN_NAME = r"[A-Z][a-z]+ [A-Z][a-z]+"
COLON_CAST_RE = re.compile(rf"[:：]\s*(?:{_LATIN_NAME},\s*)+{_LATIN_NAME}")
WHOLE_CAST_RE = re.compile(rf"^(?:{_LATIN_NAME},\s*){{2,}}{_LATIN_NAME}\.?\s*$")
# Japanese cast run: 3+ kanji names separated by 、or space.
JP_CAST_RE = re.compile(r"(?:[一-龥]{2,4}[、\s]){2,}[一-龥]{2,4}")

MIN_NAME_LEN = 3  # shorter aliases are noise-prone as substring matches


def hidden_reason(
    item: VideoItem,
    own_names: list[str] | None = None,
    roster_names: list[str] | None = None,
) -> str | None:
    """Return why the item must not enter the library, or None to keep it.

    ``own_names`` (the synced star's name/jp) are excluded from the roster
    mention check — sukebei uploaders routinely tag torrents with the star's
    own name.
    """
    if item.star_count > 1:
        return "star_count"

    return xstream_core.py_hidden_reason(
        item.code,
        item.title,
        max(0, item.star_count),
        [m.resolution for m in item.magnets],
        list(own_names or ()),
        list(roster_names or ()),
    )


def drop_hidden(
    items: list[VideoItem],
    own_names: list[str] | None = None,
    roster_names: list[str] | None = None,
) -> tuple[list[VideoItem], list[tuple[str, str]]]:
    """Split items into (kept, [(code, reason)])."""
    kept: list[VideoItem] = []
    dropped: list[tuple[str, str]] = []
    for it in items:
        reason = hidden_reason(it, own_names, roster_names)
        if reason:
            dropped.append((it.code, reason))
        else:
            kept.append(it)
    return kept, dropped
