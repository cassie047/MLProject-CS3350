#!/usr/bin/env python3
"""Back up the Sketch Collector data from Supabase.

Creates (inside --out, default ./backup):
  drawings.csv                          every row of the `drawings` table
  drawings.json                         the same rows as JSON
  snapshots/drawings_<UTC time>.csv     a dated copy from each run
  sketches/<class_label>/<file>.png     every PNG (only new files are downloaded)

Usage:
  export SUPABASE_SECRET_KEY='sb_secret_...'    # never commit this key
  python3 scripts/backup.py
  python3 scripts/backup.py --out /path/to/backup

  python3 scripts/backup.py --anonymize        # offline: build a shareable zip

--anonymize needs no key and no network. It reads the existing backup and
writes <out>/sketches_anon.zip with nicknames replaced by artist_01, artist_02…
and user_id / created_at removed, ready to hand in with the notebook.

If SUPABASE_SECRET_KEY is not set, the script asks for it (input is hidden).
Uses only the Python standard library (Python 3.9+), so nothing to install.
"""

import argparse
import csv
import getpass
import json
import os
import sys
import zipfile
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://koojhbsgfywwmghqvanw.supabase.co")
TABLE = "drawings"
BUCKET = "sketches"
COLUMNS = ["id", "user_id", "artist_id", "class_label", "image_path", "app_version", "created_at"]
CLASSES = ["key", "cat", "t_shirt", "crown", "camera",
           "guitar", "clock", "flower", "envelope", "house"]
PAGE_SIZE = 1000  # Supabase returns at most 1000 rows per request by default


# ---------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------
def auth_headers(key):
    headers = {"apikey": key}
    # Legacy service_role keys are JWTs and also go in Authorization.
    # New sb_secret_ keys only go in the apikey header.
    if not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    return headers


def http(url, key, json_body=None, method=None):
    headers = auth_headers(key)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    method = method or ("POST" if data is not None else "GET")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.read()
    except urllib.error.HTTPError as err:
        detail = err.read().decode(errors="replace")[:300]
        sys.exit(f"HTTP {err.code} from {url}\n{detail}")
    except urllib.error.URLError as err:
        sys.exit(f"Could not reach Supabase ({err.reason}). Is the project paused?")


# ---------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------
def fetch_rows(key):
    rows, offset = [], 0
    while True:
        url = (f"{SUPABASE_URL}/rest/v1/{TABLE}?select={','.join(COLUMNS)}"
               f"&order=created_at.asc,id.asc&limit={PAGE_SIZE}&offset={offset}")
        page = json.loads(http(url, key))
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows
        offset += PAGE_SIZE


def list_bucket(key):
    """Return {'class_label/file.png': created_at} for every file in the bucket."""
    paths = {}
    for cls in CLASSES:
        offset = 0
        while True:
            items = json.loads(http(
                f"{SUPABASE_URL}/storage/v1/object/list/{BUCKET}", key,
                {"prefix": cls, "limit": PAGE_SIZE, "offset": offset,
                 "sortBy": {"column": "name", "order": "asc"}},
            ))
            for item in items:
                if item.get("id"):  # sub-folders have no id
                    paths[f"{cls}/{item['name']}"] = item.get("created_at") or ""
            if len(items) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
    return paths


def find_mismatches(rows, bucket_paths):
    """Compare the table with the bucket.

    rows:         list of dicts from the drawings table (each has 'image_path')
    bucket_paths: set of 'class_label/file.png' paths that exist in the bucket

    Returns (missing, orphans), both sets of paths:
      missing - paths that have a row in the table but no file in the bucket
      orphans - files in the bucket that have no row in the table
    """
    db_paths = {row["image_path"] for row in rows}
    missing = db_paths - bucket_paths
    orphans = bucket_paths - db_paths
    return missing, orphans


# ---------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------
def write_metadata(rows, out):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    (out / "snapshots").mkdir(parents=True, exist_ok=True)
    for path in (out / "drawings.csv", out / "snapshots" / f"drawings_{stamp}.csv"):
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
    (out / "drawings.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


def download_images(rows, key, out):
    """Download PNGs that aren't in the backup yet. Returns how many were new."""
    new = 0
    for row in rows:
        dest = out / "sketches" / row["image_path"]
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = http(f"{SUPABASE_URL}/storage/v1/object/authenticated/{BUCKET}/"
                    f"{quote(row['image_path'])}", key)
        # Write to a temp name first so an interrupted run never leaves a
        # half-written PNG that later runs would skip.
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        new += 1
        if new % 25 == 0:
            print(f"  …{new} downloaded")
    return new


# ---------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------
def print_summary(rows, new_images, missing, orphans, out):
    real = [r for r in rows if not r["app_version"].startswith("0.")]
    per_class = Counter(r["class_label"] for r in real)
    artists = {r["artist_id"] for r in real}

    print(f"\nBackup written to {out.resolve()}")
    print(f"  rows in table:       {len(rows)}  ({len(rows) - len(real)} are 0.x test rows)")
    print(f"  new PNGs downloaded: {new_images}")
    print(f"\nReal drawings (app_version 1.x+): {len(real)} from {len(artists)} artists")
    for cls in CLASSES:
        print(f"  {cls:<9} {per_class[cls]:>4}  {'#' * per_class[cls]}")

    if missing:
        print(f"\n⚠ {len(missing)} rows have no PNG in the bucket (not downloaded):")
        for p in sorted(missing)[:10]:
            print(f"    {p}")
    if orphans:
        print(f"\n⚠ {len(orphans)} PNGs in the bucket have no row "
              "(a few can be uploads in progress; rerun later to check):")
        for p in sorted(orphans)[:10]:
            print(f"    {p}")


# ---------------------------------------------------------------------
# Orphan cleanup (only with --delete-orphans)
# ---------------------------------------------------------------------
ORPHAN_MIN_AGE = timedelta(minutes=15)  # younger files may be uploads in progress


def is_old_enough(created_at):
    if not created_at:
        return False
    # e.g. "2026-12-07T23:10:11.123Z"; Python 3.9 can't parse the "Z" or
    # every fraction length, so keep just the seconds part.
    uploaded = datetime.strptime(created_at[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - uploaded > ORPHAN_MIN_AGE


def delete_orphans(orphans, bucket, rows, key, out):
    """Delete bucket files with no row, and move local backup PNGs with no
    row into out/trash/<UTC time>/ (so a mistaken SQL delete can still be
    recovered from the backup). Asks for confirmation first."""
    remote = sorted(p for p in orphans if is_old_enough(bucket[p]))
    skipped = len(orphans) - len(remote)
    row_paths = {r["image_path"] for r in rows}
    sketches_dir = out / "sketches"
    local = sorted(p for p in sketches_dir.glob("*/*.png")
                   if p.relative_to(sketches_dir).as_posix() not in row_paths)

    if not remote and not local:
        print("\nNo orphans to delete.")
        return
    trash_dir = out / "trash" / datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    print("\nAbout to:")
    print(f"  PERMANENTLY delete {len(remote)} orphan PNGs from the Supabase bucket")
    print(f"  move {len(local)} local PNGs that no longer have a row to {trash_dir}")
    if skipped:
        print(f"  (skipping {skipped} bucket files younger than 15 minutes)")
    for p in remote[:20]:
        print(f"    bucket: {p}")
    for p in local[:20]:
        print(f"    local:  {p}")
    if input("Type 'delete' to confirm: ").strip() != "delete":
        print("Nothing deleted.")
        return

    # The Storage API deletes many files in one call.
    for i in range(0, len(remote), 100):
        http(f"{SUPABASE_URL}/storage/v1/object/{BUCKET}", key,
             {"prefixes": remote[i:i + 100]}, method="DELETE")
    for p in local:
        dest = trash_dir / p.relative_to(sketches_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        p.replace(dest)
    print(f"Deleted {len(remote)} bucket files; moved {len(local)} local files to trash.")
    if local:
        print(f"  To undo the local part, move the files in {trash_dir} back into {sketches_dir}.")


# ---------------------------------------------------------------------
# Anonymized export (only with --anonymize; works offline)
# ---------------------------------------------------------------------
ANON_COLUMNS = ["id", "artist_id", "class_label", "image_path", "app_version"]


def make_artist_map(rows):
    """Decide the anonymous name for every artist.

    rows: real drawings (dicts with 'artist_id', 'user_id', 'created_at'),
          oldest first.
    Returns a dict that maps artist_key(row) -> anonymous name like 'artist_01'.
    """
    rows = sorted(rows, key=lambda r: r["created_at"])
    artist_map = {}
    for i, row in enumerate(rows):
        key = artist_key(row)
        if key not in artist_map:
            artist_map[key] = f"artist_{len(artist_map) + 1:02d}"
    return artist_map


def artist_key(row):
    """What counts as 'one artist' when building the map. Must match the
    keys make_artist_map returns."""
    return row["artist_id"]


def write_anonymized_zip(out):
    with open(out / "drawings.csv", newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if not r["app_version"].startswith("0.")]
    rows = [r for r in rows if (out / "sketches" / r["image_path"]).exists()]
    if not rows:
        sys.exit(f"No backed-up drawings found in {out}. Run the normal backup first.")

    names = make_artist_map(rows)
    zip_path = out / "sketches_anon.zip"
    anon_rows = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            artist = names[artist_key(r)]
            new_path = f"{r['class_label']}/{artist}_{r['id']}.png"
            z.write(out / "sketches" / r["image_path"], f"sketches/{new_path}")
            anon_rows.append({"id": r["id"], "artist_id": artist,
                              "class_label": r["class_label"],
                              "image_path": new_path, "app_version": r["app_version"]})
        lines = [",".join(ANON_COLUMNS)]
        lines += [",".join(row[c] for c in ANON_COLUMNS) for row in anon_rows]
        z.writestr("drawings.csv", "\n".join(lines) + "\n")

    print(f"Wrote {zip_path.resolve()}")
    print(f"  {len(anon_rows)} drawings from {len(set(names.values()))} artists "
          f"({zip_path.stat().st_size / 1e6:.1f} MB)")


def main():
    parser = argparse.ArgumentParser(description="Back up Sketch Collector data from Supabase.")
    parser.add_argument("--out", default="backup", help="backup folder (default: ./backup)")
    parser.add_argument("--delete-orphans", action="store_true",
                        help="after backing up, delete PNGs (in the bucket and the local "
                             "backup) that have no row in the table; asks first")
    parser.add_argument("--anonymize", action="store_true",
                        help="offline: write <out>/sketches_anon.zip from the existing "
                             "backup with artist names replaced and user_id removed")
    args = parser.parse_args()

    if args.anonymize:
        write_anonymized_zip(Path(args.out))
        return

    key = os.environ.get("SUPABASE_SECRET_KEY") or getpass.getpass(
        "Supabase secret key (input hidden): ").strip()
    if not key:
        sys.exit("No key given.")
    out = Path(args.out)

    print("Fetching the drawings table…")
    rows = fetch_rows(key)
    print("Listing the sketches bucket…")
    bucket = list_bucket(key)

    missing, orphans = find_mismatches(rows, set(bucket))
    write_metadata(rows, out)
    print("Downloading new PNGs…")
    new_images = download_images([r for r in rows if r["image_path"] not in missing], key, out)
    print_summary(rows, new_images, missing, orphans, out)

    if args.delete_orphans:
        delete_orphans(orphans, bucket, rows, key, out)


if __name__ == "__main__":
    main()
