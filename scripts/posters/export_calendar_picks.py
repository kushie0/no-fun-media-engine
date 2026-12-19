#!/usr/bin/env python3
"""Publish the review page's poster picks to a gh-pages checkout.

    python scripts/posters/export_calendar_picks.py --picks <calendar_picks.json> \
        --images <posters dir> --out <gh-pages checkout>

The review page writes calendar_picks.json (calendar_picks.py v1) plus its picked images.
This export copies only the picked listing posters into <out>/posters/ as
posters/<night>_<listing id>.jpg (RGB, fit 480x720, JPEG q80), removes stale
posters/<night>_*.jpg files no pick points to, writes posters/picks.json (only the
v1 fields: file and picked_at, no picker names or accounts), and refreshes
posters/popular.json from the same picks (likes and caption prices when the picks carry
them; existing values are kept for picks that stay). Standard library + ImageMagick.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import calendar_picks  # noqa: E402

NIGHT_IMAGE = re.compile(r"^(\d{4}-\d{2}-\d{2})_.*\.jpg$")
PRICE_RE = re.compile(r"\$\s?(\d+)")


def _magick() -> str | None:
    found = shutil.which("magick")
    if not found:
        print("export_calendar_picks: ImageMagick (magick) is required to convert images", file=sys.stderr)
    return found


def _source_for(images: Path, entry: dict, out: Path, old_entry: dict | None, desired_name: str) -> Path | None:
    """Find the original picked image: in --images (by src or file basename), in --out's
    existing posters/ copy, or the old public pick's file."""
    names: list[str] = []
    for field in ("src", "file"):
        value = entry.get(field)
        if isinstance(value, str) and value:
            name = Path(value).name
            if name not in names:
                names.append(name)
    for base in (images, images / "posters"):
        for name in names:
            candidate = base / name
            if candidate.is_file():
                return candidate
    for value in (entry.get("src"), f"posters/{desired_name}"):
        if isinstance(value, str) and value:
            candidate = out / value
            if candidate.is_file():
                return candidate
    if isinstance(old_entry, dict) and isinstance(old_entry.get("src"), str):
        candidate = out / old_entry["src"]
        if candidate.is_file():
            return candidate
    return None


def _write_poster(src: Path, dest: Path) -> bool:
    """Convert one image to RGB JPEG fit 480x720, q80. Leaves an identical file untouched."""
    if src.resolve() == dest.resolve() and dest.suffix.lower() in (".jpg", ".jpeg"):
        return True
    magick = _magick()
    if not magick:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp.jpg")
    try:
        subprocess.run(
            [magick, str(src), "-auto-orient", "-background", "black", "-alpha", "remove", "-alpha", "off",
             "-resize", "480x720", "-strip", "-colorspace", "sRGB", "-type", "TrueColor",
             "-quality", "80", str(tmp)],
            check=True, capture_output=True, text=True)
        if dest.exists() and dest.read_bytes() == tmp.read_bytes():
            tmp.unlink()
        else:
            tmp.replace(dest)
        return True
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"export_calendar_picks: could not convert {src}: {exc}", file=sys.stderr)
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _valid_pick_keys(out: Path) -> set[str] | None:
    """Keys the calendar's events.json can match, same rule as build.apply_picks."""
    path = out / "events.json"
    if not path.exists():
        return None
    try:
        nights = json.loads(path.read_text(encoding="utf-8")).get("nights", [])
    except (OSError, ValueError):
        return None
    per_night: dict[str, int] = {}
    for n in nights:
        per_night[n["start"][:10]] = per_night.get(n["start"][:10], 0) + 1
    valid: set[str] = set()
    for n in nights:
        night = n["start"][:10]
        tail = (n.get("page_url") or "").rstrip("/").rsplit("/", 1)[-1]
        lid = "" if tail == "events" else tail
        valid.add(calendar_picks.key(night, lid))
        if per_night[night] == 1:
            valid.add(calendar_picks.key(night))
    return valid


def _popular_entry(raw: dict, old: dict | None) -> dict:
    """Refresh one popular.json entry from the pick's optional metadata; keep old values."""
    out: dict = {}
    if isinstance(old, dict):
        for field in ("likes", "price", "sold_out"):
            if field in old:
                out[field] = old[field]
    if isinstance(raw.get("likes"), int) and not isinstance(raw.get("likes"), bool):
        out["likes"] = raw["likes"]
    if isinstance(raw.get("sold_out"), bool):
        out["sold_out"] = raw["sold_out"]
    if isinstance(raw.get("price"), int) and not isinstance(raw.get("price"), bool):
        out["price"] = raw["price"]
    caption = raw.get("caption")
    if isinstance(caption, str):
        prices = [int(v) for v in PRICE_RE.findall(caption) if 0 < int(v) < 10000]
        if prices:
            out["price"] = max(prices)
    return {k: v for k, v in out.items() if v is not None}


def export(picks_path: Path, images: Path, out: Path) -> dict:
    """Write the picked posters into out/posters and return the summary counts."""
    try:
        raw = json.loads(Path(picks_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw_listings = raw.get("listings") if isinstance(raw, dict) and isinstance(raw.get("listings"), dict) else {}
    picks = calendar_picks.load(Path(picks_path))
    old_picks = calendar_picks.load(out / "posters" / "picks.json")
    try:
        old_popular = json.loads((out / "posters" / "popular.json").read_text(encoding="utf-8"))
        if not isinstance(old_popular, dict):
            old_popular = {}
    except (OSError, ValueError):
        old_popular = {}
    valid_keys = _valid_pick_keys(out)

    new_picks = calendar_picks.empty()
    old_listings = old_picks.get("listings", {})
    old_hashes: dict[str, str] = {}
    for key, old_entry in old_listings.items():
        src = old_entry.get("src") if isinstance(old_entry, dict) else None
        if isinstance(src, str) and (out / src).is_file():
            old_hashes[key] = hashlib.sha256((out / src).read_bytes()).hexdigest()
    added: list[str] = []
    changed: list[str] = []
    unmatched: list[str] = []
    kept_keys: list[str] = []
    desired: set[str] = set()
    new_files: dict[str, Path] = {}
    popular: dict[str, dict] = {}

    # Listings
    for key in sorted(picks.get("listings", {})):
        entry = picks["listings"][key]
        raw_entry = raw_listings.get(key) if isinstance(raw_listings.get(key), dict) else entry
        night, _, lid = key.partition("/")
        file = entry.get("file")
        file = Path(str(file)).name if isinstance(file, str) and file else None
        picked_at = str(entry.get("picked_at") or "")
        old_entry = old_listings.get(key) if isinstance(old_listings.get(key), dict) else None
        if valid_keys is not None and key not in valid_keys:
            unmatched.append(f"{key} (no listing in events.json)")

        src = entry.get("src")
        if src is None:
            try:
                calendar_picks.set_listing(new_picks, night, lid, file, None, picked_at)
            except ValueError:
                unmatched.append(f"{key} (bad pick)")
                continue
            kept_keys.append(key)
            continue

        desired_name = f"{night}_{lid}.jpg"
        desired_rel = f"posters/{desired_name}"
        source = _source_for(images, entry, out, old_entry, desired_name)
        if source is None or not _write_poster(source, out / "posters" / desired_name):
            unmatched.append(f"{key} (image not found: {Path(str(src)).name})")
            continue
        desired.add(desired_name)
        new_files[key] = out / "posters" / desired_name
        try:
            calendar_picks.set_listing(new_picks, night, lid, file, desired_rel, picked_at)
        except ValueError:
            unmatched.append(f"{key} (bad pick)")
            desired.discard(desired_name)
            continue
        kept_keys.append(key)

        # popular.json: only picked listings that still have a poster
        old_key_pop = old_popular.get(key) if isinstance(old_popular.get(key), dict) else None
        pop = _popular_entry(raw_entry, old_key_pop)
        if pop:
            popular[key] = pop

    # Months: keep month picks/taps, copy a new month image when the picks carry one
    for month in sorted(picks.get("months", {})):
        entry = picks["months"][month]
        raw_entry = raw.get("months", {}).get(month) if isinstance(raw.get("months"), dict) else entry
        if not isinstance(raw_entry, dict):
            raw_entry = entry
        file = entry.get("file")
        file = Path(str(file)).name if isinstance(file, str) and file else None
        picked_at = str(entry.get("picked_at") or "")
        src = entry.get("src")
        taps = entry.get("taps")
        new_src = None
        if src is not None:
            desired_rel = f"posters/{month}.jpg"
            source = _source_for(images, entry, out, entry, f"{month}.jpg")
            if source is None or not _write_poster(source, out / "posters" / f"{month}.jpg"):
                unmatched.append(f"month {month} (image not found)")
                continue
            new_src = desired_rel
        try:
            calendar_picks.set_month(new_picks, month, file, new_src, taps, picked_at)
        except ValueError:
            unmatched.append(f"month {month} (bad pick)")

    # Remove old picked poster files no pick points to any more. Files in posters/ that were
    # never picked (extra_nights.json point at one) are left alone.
    removed_files: list[str] = []
    old_files = {Path(str(e.get("src"))).name for e in old_listings.values()
                 if isinstance(e, dict) and isinstance(e.get("src"), str) and NIGHT_IMAGE.match(Path(str(e.get("src"))).name)}
    posters_dir = out / "posters"
    if posters_dir.is_dir():
        for path in sorted(posters_dir.iterdir()):
            if path.is_file() and path.name in old_files and path.name not in desired:
                path.unlink()
                removed_files.append(path.name)

    updated = str(picks.get("updated") or "")
    if not updated:
        dates = [str(e.get("picked_at") or "") for e in new_picks["listings"].values()]
        updated = max(dates) if dates else ""
    new_picks["updated"] = updated
    calendar_picks.save(new_picks, out / "posters" / "picks.json")
    (out / "posters" / "popular.json").write_text(
        json.dumps(popular, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    new_keys = set(new_picks.get("listings", {}))
    old_keys = set(old_listings)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    for key in sorted(new_keys & old_keys):
        old_entry = old_listings[key]
        new_entry = new_picks["listings"][key]
        new_path = new_files.get(key)
        new_hash = hashlib.sha256(new_path.read_bytes()).hexdigest() if new_path else None
        if old_entry != new_entry or (new_entry.get("src") and old_hashes.get(key) != new_hash):
            changed.append(key)
    summary = {
        "added": added,
        "changed": changed,
        "removed": removed,
        "unmatched": unmatched,
        "removed_files": removed_files,
        "picked": kept_keys,
        "files": sorted(desired),
        "popular": sorted(popular),
    }
    print(f"export: added {len(added)}, changed {len(changed)}, removed {len(removed)}, "
          f"unmatched {len(unmatched)}")
    for label in ("added", "changed", "removed"):
        for key in summary[label]:
            print(f"  {label}: {key}")
    for item in unmatched:
        print(f"  unmatched: {item}")
    for name in removed_files:
        print(f"  removed file: {name}")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--picks", type=Path, required=True, help="review page calendar_picks.json")
    parser.add_argument("--images", type=Path, required=True, help="review page picked images directory")
    parser.add_argument("--out", type=Path, required=True, help="gh-pages checkout to update")
    args = parser.parse_args(argv)
    export(args.picks, args.images, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
