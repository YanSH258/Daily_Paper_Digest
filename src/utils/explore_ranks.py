"""Offline journal badges. A publication year is not a metrics edition."""

import csv
import html
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path


def clean_name(text):
    return " ".join(html.unescape(text or "").split())


def name_key(text):
    text = unicodedata.normalize("NFKC", clean_name(text)).casefold()
    return " ".join(re.sub(r"[\s:–—-]+", " ", text.replace("&", " and ")).split())


@lru_cache(maxsize=2)
def _load(path, modified):
    index = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                badge = dict(
                    cas_zone=int(row["cas"]),
                    jcr=row["quartile"] or None,
                    impact_factor=float(row["if"]) if row["if"] else None,
                    cas_top=row["top"] == "1",
                    metric_source="cas2025",
                    _serials=row["issn"].split(";"),
                )
                for k in [name_key(row["name"]), *row["issn"].split(";")]:
                    if k:
                        index[k] = None if k in index else badge
    except (OSError, UnicodeError, ValueError, KeyError, csv.Error, AttributeError):
        logging.getLogger(__name__).warning("期刊分区缓存无效，回退至本地期刊指标")
        return {}
    return index


def ranks(db_path):
    path = Path(db_path).with_name("cas2025.csv")
    return _load(path, path.stat().st_mtime_ns) if path.is_file() else {}


def annotate(p, index, metrics, scu=None):
    p["journal"] = clean_name(p.get("journal"))
    key = name_key(p["journal"])
    local = metrics.get(key)
    entry = index.get(key)
    if key not in index and local:
        entry = index.get(local["issn"]) or index.get(name_key(local["full_name"]))
    if scu:
        candidates = set((entry or {}).get("_serials", []))
        if local and local["issn"]:
            candidates.add(local["issn"])
        matches = [scu[name_key(v)] for v in candidates if name_key(v) in scu]
        if key in scu:
            matches.append(scu[key])
        if matches and matches[0] and all(m == matches[0] for m in matches):
            p.update(matches[0])
    if entry:
        p.update({k: v for k, v in entry.items() if k != "_serials"})
    elif local and key not in index:
        p.update(
            impact_factor=local["if_value"],
            cas_zone=local["cas_zone"],
            metric_date=local["updated_at"],
            metric_source="local",
        )


@lru_cache(maxsize=2)
def _scu(path, modified):
    import json

    names, aliases, serials = {}, {}, {}
    try:
        data = json.loads(path.read_text("utf8"))
        for row in data["records"]:
            rank = row["scu"]
            if rank["grade"] not in ("A", "A-", "B", "C", "D", "E"):
                continue
            info = dict(
                scu_grade=rank["grade"],
                scu_field=rank["field"],
                scu_page=int(rank["page"]),
                scu_version=data["version"],
            )
            for table, keys in (
                (names, [row["name"]]),
                (aliases, row["abbrs"]),
                (serials, row["issns"]),
            ):
                for value in keys:
                    k = name_key(value)
                    if k:
                        table[k] = None if k in table and table[k] != info else info
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        logging.getLogger(__name__).warning("川大期刊分级缓存无效")
        return {}
    return {**aliases, **names, **serials}


def scu_ranks(db_path):
    path = Path(db_path).with_name("scu-ranks.json")
    return _scu(path, path.stat().st_mtime_ns) if path.is_file() else {}
