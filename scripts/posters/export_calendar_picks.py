#!/usr/bin/env python3
"""Publish the review page's poster picks to a gh-pages checkout.

    python scripts/posters/export_calendar_picks.py --picks <calendar_picks.json> \
        --images <posters dir> --out <gh-pages checkout>

The review page writes calendar_picks.json (calendar_picks.py v1) plus its picked images.
This export validates the whole input first, stages every converted listing poster, and
only then publishes: posters/<night>_<listing id>.jpg (RGB, fit 480x720, JPEG q80),
stale picked-poster removal, posters/picks.json (v1 fields only: file and picked_at, no
picker names or accounts), and posters/popular.json. Any invalid/empty input, missing
image or conversion failure exits nonzero before the checkout is changed. Month posters
keep their own dimensions (taps are rescaled only if the written size differs).
Standard library + ImageMagick.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import calendar_picks  # noqa: E402

NIGHT_IMAGE = re.compile(r"^(\d{4}-\d{2}-\d{2})_.*\.jpg$")
PRICE_RE = re.compile(r"\$\s?(\d+)")


class ExportError(Exception):
    """Invalid input or a failed image step; nothing in the checkout is touched."""


def _magick() -> str:
    found = shutil.which("magick")
    if not found:
        raise ExportError("ImageMagick (magick) is required to convert images")
    return found


def _source_in_images(images: Path, entry: dict) -> Path | None:
    """Find the picked original in --images by its src or file basename."""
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
    return None


def _convert(src: Path, dest: Path, *, resize: bool) -> None:
    """Convert one image to RGB JPEG (fit 480x720 q80 for listings; own size for months)."""
    magick = _magick()
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [magick, str(src), "-auto-orient", "-background", "black", "-alpha", "remove", "-alpha", "off"]
    if resize:
        cmd += ["-resize", "480x720"]
    cmd += ["-strip", "-colorspace", "sRGB", "-type", "TrueColor", "-quality", "80", str(dest)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ExportError(f"could not convert {src}: {exc}") from exc
    if not dest.is_file() or dest.stat().st_size == 0:
        raise ExportError(f"conversion produced no image for {src}")


def _image_size(path: Path) -> tuple[int, int]:
    magick = _magick()
    try:
        out = subprocess.check_output(
            [magick, "identify", "-format", "%w %h", str(path)], text=True, stderr=subprocess.STDOUT)
        w, h = (int(v) for v in out.split()[:2])
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise ExportError(f"could not read image size for {path}: {exc}") from exc
    return w, h


def _rescale_taps(taps: dict | None, w: int, h: int) -> dict | None:
    """Scale taps' w/h/xs/ys together if a month image's drawn size differs from its taps."""
    if not isinstance(taps, dict):
        return taps
    try:
        old_w, old_h = int(taps["w"]), int(taps["h"])
        if old_w <= 0 or old_h <= 0:
            return taps
        if (old_w, old_h) == (w, h):
            return taps
        out = dict(taps)
        out["w"], out["h"] = w, h
        out["xs"] = [round(float(v) * w / old_w) for v in taps["xs"]]
        out["ys"] = [round(float(v) * h / old_h) for v in taps["ys"]]
        return out
    except (KeyError, TypeError, ValueError):
        return taps


def _valid_pick_keys(out: Path) -> set[str] | None:
    """Keys the calendar's events.json can match, same rule as build.apply_picks."""
    path = out / "events.json"
    if not path.exists():
        return None
    try:
        nights = json.loads(path.read_text(encoding="utf-8")).get("nights", [])
    except (OSError, ValueError, TypeError):
        return None
    per_night: dict[str, int] = {}
    for n in nights:
        try:
            per_night[n["start"][:10]] = per_night.get(n["start"][:10], 0) + 1
        except (KeyError, TypeError):
            return None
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


def _load_and_validate(picks_path: Path) -> tuple[dict, dict, dict]:
    """Strictly load the review picks; raise ExportError on unreadable/invalid/empty input."""
    picks_path = Path(picks_path)
    try:
        raw = json.loads(picks_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExportError(f"cannot read picks file {picks_path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("version") != calendar_picks.VERSION:
        raise ExportError(f"{picks_path}: not a version {calendar_picks.VERSION} picks file")
    raw_listings = raw.get("listings")
    raw_months = raw.get("months")
    if raw_listings is None:
        raw_listings = {}
    if raw_months is None:
        raw_months = {}
    if not isinstance(raw_listings, dict) or not isinstance(raw_months, dict):
        raise ExportError(f"{picks_path}: listings and months must be objects")
    if not raw_listings and not raw_months:
        raise ExportError(f"{picks_path}: picks file is empty")

    loaded = calendar_picks.load(picks_path)
    if set(loaded.get("listings", {})) != set(raw_listings):
        raise ExportError(f"{picks_path}: one or more listing picks are invalid")
    if set(loaded.get("months", {})) != set(raw_months):
        raise ExportError(f"{picks_path}: one or more month picks are invalid")

    validated = calendar_picks.empty()
    validated["updated"] = str(raw.get("updated") or "")
    for key in sorted(raw_listings):
        entry = raw_listings[key]
        if not isinstance(entry, dict):
            raise ExportError(f"bad listing pick {key}: not an object")
        night, _, lid = key.partition("/")
        file = entry.get("file")
        src = entry.get("src")
        if (file is None) != (src is None):
            raise ExportError(f"bad listing pick {key}: file and src must both be null or both set")
        file = Path(str(file)).name if file is not None and str(file) else None
        src = str(src) if src is not None else None
        picked_at = str(entry.get("picked_at") or "")
        try:
            calendar_picks.set_listing(validated, night, lid, file, src, picked_at)
        except ValueError as exc:
            raise ExportError(f"bad listing pick {key}: {exc}") from exc

    for month in sorted(raw_months):
        entry = raw_months[month]
        if not isinstance(entry, dict):
            raise ExportError(f"bad month pick {month}: not an object")
        file = entry.get("file")
        file = Path(str(file)).name if file is not None and str(file) else None
        src = str(entry["src"]) if entry.get("src") is not None else None
        picked_at = str(entry.get("picked_at") or "")
        taps = entry.get("taps")
        try:
            calendar_picks.set_month(validated, month, file, src, taps, picked_at)
        except ValueError as exc:
            raise ExportError(f"bad month pick {month}: {exc}") from exc
    validated["updated"] = str(raw.get("updated") or "")
    return validated, raw_listings, raw_months


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


def export(picks_path: Path, images: Path, out: Path) -> dict:
    """Validate, stage and publish picked posters. Raises ExportError without touching out."""
    out = Path(out)
    images = Path(images)
    if not out.is_dir():
        raise ExportError(f"output checkout does not exist or is not a directory: {out}")
    posters_dir = out / "posters"
    picks, raw_listings, raw_months = _load_and_validate(Path(picks_path))
    old_picks = calendar_picks.load(posters_dir / "picks.json")
    old_listings = old_picks.get("listings", {})
    old_months = old_picks.get("months", {})
    try:
        old_popular = json.loads((posters_dir / "popular.json").read_text(encoding="utf-8"))
        if not isinstance(old_popular, dict):
            old_popular = {}
    except (OSError, ValueError):
        old_popular = {}
    valid_keys = _valid_pick_keys(out)

    posters_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".picks_export_", dir=str(out)))
    try:
        new_picks = calendar_picks.empty()
        new_picks["updated"] = picks.get("updated") or ""
        old_hashes: dict[str, str] = {}
        for key, old_entry in old_listings.items():
            src = old_entry.get("src") if isinstance(old_entry, dict) else None
            if isinstance(src, str) and (out / src).is_file():
                old_hashes[key] = hashlib.sha256((out / src).read_bytes()).hexdigest()

        unmatched: list[str] = []
        kept_keys: list[str] = []
        desired: set[str] = set()
        new_files: dict[str, Path] = {}
        installs: list[tuple[Path, Path]] = []   # (staged file, final path)
        popular: dict[str, dict] = {}

        # Listings: validate every image/source before any publish
        for key in sorted(picks.get("listings", {})):
            entry = picks["listings"][key]
            raw_entry = raw_listings.get(key) if isinstance(raw_listings.get(key), dict) else entry
            night, _, lid = key.partition("/")
            file = entry.get("file")
            picked_at = str(entry.get("picked_at") or "")
            old_entry = old_listings.get(key) if isinstance(old_listings.get(key), dict) else None
            if valid_keys is not None and key not in valid_keys:
                unmatched.append(f"{key} (no listing in events.json)")

            src = entry.get("src")
            if src is None:
                # file is None too (enforced above)
                calendar_picks.set_listing(new_picks, night, lid, None, None, picked_at)
                kept_keys.append(key)
                continue

            desired_name = f"{night}_{lid}.jpg"
            desired_rel = f"posters/{desired_name}"
            preview = {"night": night, "listing_id": lid, "file": file,
                       "src": desired_rel, "picked_at": picked_at}
            unchanged = old_entry == preview
            final_path = posters_dir / desired_name

            keep_existing = unchanged and final_path.is_file()
            if keep_existing:
                desired.add(desired_name)
                new_files[key] = final_path
            else:
                # Old-image fallback only for unchanged picks; changed/new picks need --images.
                source = _source_in_images(images, entry)
                if source is None and unchanged and old_entry and isinstance(old_entry.get("src"), str):
                    old_path = out / old_entry["src"]
                    if old_path.is_file():
                        source = old_path
                if source is None:
                    raise ExportError(f"image not found for {key}: {Path(str(src)).name}")
                staged = staging / desired_name
                _convert(source, staged, resize=True)
                installs.append((staged, final_path))
                desired.add(desired_name)
                new_files[key] = final_path

            calendar_picks.set_listing(new_picks, night, lid, file, desired_rel, picked_at)
            kept_keys.append(key)
            old_key_pop = old_popular.get(key) if isinstance(old_popular.get(key), dict) else None
            pop = _popular_entry(raw_entry, old_key_pop)
            if pop:
                popular[key] = pop

        # Months: preserve the poster's own dimensions (or rescale taps together if they differ)
        for month in sorted(picks.get("months", {})):
            entry = picks["months"][month]
            raw_entry = raw_months.get(month) if isinstance(raw_months.get(month), dict) else entry
            file = entry.get("file")
            picked_at = str(entry.get("picked_at") or "")
            src = entry.get("src")
            taps = entry.get("taps")
            new_src = None
            if src is not None:
                desired_rel = f"posters/{month}.jpg"
                preview = {"file": file, "src": desired_rel, "picked_at": picked_at, "taps": taps}
                old_entry = old_months.get(month) if isinstance(old_months.get(month), dict) else None
                unchanged = old_entry == preview
                final_path = posters_dir / f"{month}.jpg"
                if unchanged and final_path.is_file():
                    new_src = desired_rel
                else:
                    source = _source_in_images(images, entry)
                    if source is None and unchanged and old_entry and isinstance(old_entry.get("src"), str):
                        old_path = out / old_entry["src"]
                        if old_path.is_file():
                            source = old_path
                    if source is None:
                        raise ExportError(f"image not found for month {month}")
                    staged = staging / f"{month}.jpg"
                    _convert(source, staged, resize=False)
                    w, h = _image_size(staged)
                    taps = _rescale_taps(taps, w, h)
                    installs.append((staged, final_path))
                    new_src = desired_rel
            calendar_picks.set_month(new_picks, month, file, new_src, taps, picked_at)
            # Month image edits do not change listing counts; keep raw for future metadata if needed.

        updated = str(picks.get("updated") or "")
        if not updated:
            dates = [str(e.get("picked_at") or "") for e in new_picks["listings"].values()]
            updated = max(dates) if dates else ""
        new_picks["updated"] = updated

        # ---- all inputs validated and staged; publish from here ----
        for staged, final_path in installs:
            os.replace(staged, final_path)

        calendar_picks.save(new_picks, posters_dir / "picks.json")
        _atomic_write(posters_dir / "popular.json",
                      json.dumps(popular, indent=1, sort_keys=True) + "\n")

        removed_files: list[str] = []
        old_files = {Path(str(e.get("src"))).name for e in old_listings.values()
                     if isinstance(e, dict) and isinstance(e.get("src"), str)
                     and NIGHT_IMAGE.match(Path(str(e.get("src"))).name)}
        for path in sorted(posters_dir.iterdir()):
            if path.is_file() and path.name in old_files and path.name not in desired:
                path.unlink()
                removed_files.append(path.name)

        new_keys = set(new_picks.get("listings", {}))
        old_keys = set(old_listings)
        added = sorted(new_keys - old_keys)
        removed = sorted(old_keys - new_keys)
        changed: list[str] = []
        for key in sorted(new_keys & old_keys):
            old_entry = old_listings[key]
            new_entry = new_picks["listings"][key]
            new_path = new_files.get(key)
            new_hash = hashlib.sha256(new_path.read_bytes()).hexdigest() if new_path and new_path.is_file() else None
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
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--picks", type=Path, required=True, help="review page calendar_picks.json")
    parser.add_argument("--images", type=Path, required=True, help="review page picked images directory")
    parser.add_argument("--out", type=Path, required=True, help="gh-pages checkout to update")
    args = parser.parse_args(argv)
    try:
        export(args.picks, args.images, args.out)
    except ExportError as exc:
        print(f"export_calendar_picks: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
