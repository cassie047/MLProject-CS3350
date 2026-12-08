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

If SUPABASE_SECRET_KEY is not set, the script asks for it (input is hidden).
Uses only the Python standard library (Python 3.9+), so nothing to install.
"""

import argparse
import csv
import getpass
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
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


def http(url, key, json_body=None):
    headers = auth_headers(key)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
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
    """Return the set of 'class_label/file.png' paths stored in the bucket."""
    paths = set()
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
                    paths.add(f"{cls}/{item['name']}")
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


def main():
    parser = argparse.ArgumentParser(description="Back up Sketch Collector data from Supabase.")
    parser.add_argument("--out", default="backup", help="backup folder (default: ./backup)")
    args = parser.parse_args()

    key = os.environ.get("SUPABASE_SECRET_KEY") or getpass.getpass(
        "Supabase secret key (input hidden): ").strip()
    if not key:
        sys.exit("No key given.")
    out = Path(args.out)

    print("Fetching the drawings table…")
    rows = fetch_rows(key)
    print("Listing the sketches bucket…")
    bucket_paths = list_bucket(key)

    missing, orphans = find_mismatches(rows, bucket_paths)
    write_metadata(rows, out)
    print("Downloading new PNGs…")
    new_images = download_images([r for r in rows if r["image_path"] not in missing], key, out)
    print_summary(rows, new_images, missing, orphans, out)


if __name__ == "__main__":
    main()
