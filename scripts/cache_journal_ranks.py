"""Install a local CAS 2025 snapshot from yeahzelin/journal-rank-data (GPL-3.0)."""

import csv
import io
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

REV = "b0b8759c0f6cc38536a2aafaec5c6924eeba3e91"
BASE = f"https://raw.githubusercontent.com/yeahzelin/journal-rank-data/{REV}/"


def download(path):
    for host in (
        BASE,
        f"https://cdn.jsdelivr.net/gh/yeahzelin/journal-rank-data@{REV}/",
    ):
        try:
            r = requests.get(host + path, timeout=15)
            r.raise_for_status()
            return r.content
        except requests.RequestException:
            if host != BASE:
                raise


def table(group):
    rows = list(
        csv.DictReader(io.StringIO(download(group["file"]).decode("utf-8-sig")))
    )
    if len(rows) != group["n"] or any(
        not r["name"] or r["cas"] not in ("1", "2", "3", "4") for r in rows
    ):
        raise ValueError(group["file"])
    return rows


def main():
    import json

    data = json.loads(download("manifest.json"))
    edition = next(e for e in data["editions"] if e["id"] == "cas2025")
    with ThreadPoolExecutor(4) as pool:
        rows = [row for group in pool.map(table, edition["groups"]) for row in group]
    if len(rows) != edition["total"]:
        raise ValueError("Incomplete snapshot")
    dest = Path(__file__).resolve().parents[1] / "data/db/cas2025.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=dest.parent, encoding="utf8", newline="", delete=False
    ) as f:
        writer = csv.DictWriter(f, fieldnames=edition["columns"])
        writer.writeheader()
        writer.writerows(rows)
    os.replace(f.name, dest)
    print(dest, len(rows))


if __name__ == "__main__":
    main()
