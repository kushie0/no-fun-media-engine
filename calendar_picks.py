#!/usr/bin/env python3
"""The posters a person chose on the review page, as the public calendar reads them.

Hunter (2026-12-15): the calendar shows only the poster someone picked on the review page.
`poster_match` suggests; this file records the choice; the calendar build reads it and
shows no poster for a listing nobody picked. Standard library only, no imports from this
repo, so the calendar build (`build.py` on gh-pages) can copy this one file as it is.

File: `calendar_picks.json`, written by the review page, published next to the calendar
as `posters/picks.json` together with the picked images.

    {
      "version": 1,
      "updated": "2026-12-15T10:02:11-05:00",
      "months": {
        "2026-12": {
          "file": "26-12-02_nofunshows_december-calendar-for-nofunshows-2026-december-nofuntroy_DgdLKGTsxH7.jpg",
          "src": "posters/2026-12.jpg",
          "picked_at": "2026-12-03T09:12:00-05:00",
          "taps": {"first": "2026-11-29", "w": 1440, "h": 1848,
                   "xs": [38, 233, 421, 614, 813, 1010, 1212, 1404],
                   "ys": [621, 808, 992, 1176, 1356, 1564],
                   "placed": "hand"}
        }
      },
      "listings": {
        "2026-12-12/no-fun-5-year-anniversary-show-talking-heads-cover-show": {
          "night": "2026-12-12",
          "listing_id": "no-fun-5-year-anniversary-show-talking-heads-cover-show",
          "file": "26-12-08_nofunshows_this-saturday-december-12th-join-us-in_Dgs9gLUsP1v.jpg",
          "src": "posters/2026-12-12_no-fun-5-year-anniversary-show-talking-heads-cover-show.jpg",
          "picked_at": "2026-12-09T21:40:00-05:00"
        },
        "2026-12-15/vcr-vortex-vhs-night-kill-bill-2003-kill-bill-2-2004": {
          "night": "2026-12-15", "listing_id": "vcr-vortex-vhs-night-kill-bill-2003-kill-bill-2-2004",
          "file": null, "src": null, "picked_at": "2026-12-14T11:00:00-05:00"
        }
      }
    }

- A listing's key is `<night>/<listing id>`; the listing id is the last part of its
  nofuntroy.com page URL (`page_url` in the calendar's events.json). Two shows on one night
  are two keys. A night without a listing id uses `<night>/`.
- `file` is the review page's file (for the record); `src` is the copy the calendar
  serves. `"file": null` records "no poster for this one" so the page stops asking.
- `months[YYYY-MM].taps` is exactly what `posters/posters.json` holds today (first day
  shown, poster size, column and row edges); `placed` says "hand" or "auto"
  (`month_poster.place_taps`). `month_posters()` gives the calendar that shape.
- Only `picked_at` is stored about the choice: no names or accounts go public.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

VERSION = 1
SRC_RE = re.compile(r"^posters/[A-Za-z0-9_.-]+\.(?:jpe?g|png|webp)$")   # build.py's POSTER_SRC_RE
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
NIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.@-]*$")


def key(night: str, listing_id: str = "") -> str:
    return f"{night}/{listing_id or ''}"


def empty() -> dict[str, Any]:
    return {"version": VERSION, "updated": "", "months": {}, "listings": {}}


def load(path: Path) -> dict[str, Any]:
    """Read and check a picks file. Missing or unreadable -> no picks (every listing shows
    no poster); a bad entry is skipped with a line on stderr, the rest still load."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty()
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        print(f"{path}: not a version {VERSION} picks file; showing no picked posters", file=sys.stderr)
        return empty()
    out = empty()
    out["updated"] = str(raw.get("updated") or "")
    for k, entry in (raw.get("listings") or {}).items():
        if _listing_ok(k, entry):
            out["listings"][k] = entry
        else:
            print(f"{path}: skipping listing pick {k!r}", file=sys.stderr)
    for month, entry in (raw.get("months") or {}).items():
        if _month_ok(month, entry):
            out["months"][month] = entry
        else:
            print(f"{path}: skipping month pick {month!r}", file=sys.stderr)
    return out


def _listing_ok(k: str, e: Any) -> bool:
    if not isinstance(e, dict):
        return False
    night, _, listing_id = k.partition("/")
    if not NIGHT_RE.match(night) or not ID_RE.match(listing_id):
        return False
    if e.get("night") not in (None, night) or (e.get("listing_id") or "") not in ("", listing_id):
        return False
    src = e.get("src")
    return src is None or (isinstance(src, str) and bool(SRC_RE.match(src)))


def _month_ok(month: str, e: Any) -> bool:
    if not MONTH_RE.match(month) or not isinstance(e, dict):
        return False
    src = e.get("src")
    if src is None:
        return True
    if not (isinstance(src, str) and SRC_RE.match(src)):
        return False
    taps = e.get("taps")
    if taps is None:
        return True
    try:
        date.fromisoformat(taps["first"])
        xs, ys = [int(v) for v in taps["xs"]], [int(v) for v in taps["ys"]]
        return (int(taps["w"]) > 0 and int(taps["h"]) > 0 and len(xs) == 8 and len(ys) >= 5
                and xs == sorted(xs) and ys == sorted(ys))
    except (KeyError, TypeError, ValueError):
        return False


def poster_for(picks: dict[str, Any], night: str, listing_id: str = "") -> str | None:
    """The picked poster's `src` for a listing, or None: nothing picked, or picked "none".

    No guessing: a listing with an id reads only its own key. A pick stored under the bare
    night (`<night>/`) is used only when that night has exactly one listing, which the
    caller says by passing `listing_id=""`.
    """
    entry = picks.get("listings", {}).get(key(night, listing_id))
    return entry.get("src") if entry else None


def month_posters(picks: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Month picks with tap areas, in the shape `posters/posters.json` has today."""
    out = {}
    for month, e in sorted(picks.get("months", {}).items()):
        taps = e.get("taps")
        if e.get("src") and taps:
            out[month] = {"src": e["src"], "first": taps["first"], "w": int(taps["w"]),
                          "h": int(taps["h"]), "xs": list(taps["xs"]), "ys": list(taps["ys"])}
    return out


def set_listing(picks: dict[str, Any], night: str, listing_id: str, file: str | None,
                src: str | None, picked_at: str) -> None:
    """Record a person's choice (the review page calls this; nothing automatic does)."""
    entry = {"night": night, "listing_id": listing_id, "file": file, "src": src,
             "picked_at": picked_at}
    if not _listing_ok(key(night, listing_id), entry):
        raise ValueError(f"bad pick for {night}/{listing_id}: {src!r}")
    picks.setdefault("listings", {})[key(night, listing_id)] = entry
    picks["updated"] = picked_at


def set_month(picks: dict[str, Any], month: str, file: str | None, src: str | None,
              taps: dict[str, Any] | None, picked_at: str) -> None:
    entry = {"file": file, "src": src, "picked_at": picked_at, "taps": taps}
    if not _month_ok(month, entry):
        raise ValueError(f"bad month pick for {month}: {src!r}")
    picks.setdefault("months", {})[month] = entry
    picks["updated"] = picked_at


def save(picks: dict[str, Any], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(picks, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


if __name__ == "__main__":
    # `python calendar_picks.py picks.json` prints what the calendar would show.
    data = load(Path(sys.argv[1])) if len(sys.argv) > 1 else empty()
    print(json.dumps({"months": month_posters(data),
                      "listings": {k: v.get("src") for k, v in data["listings"].items()}}, indent=1))
