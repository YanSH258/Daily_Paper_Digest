"""Cache SCU grades only from the public SCU / HX-2025 extension, without executing it."""

import io
import json
from pathlib import Path
from zipfile import ZipFile

import requests

URL = (
    "https://clients2.google.com/service/update2/crx?response=redirect&prodversion=140.0.0.0"
    "&acceptformat=crx3&x=id%3Daikhhfekpgfmdcoloneojoijaaoomnen%26uc"
)


def main():
    response = requests.get(URL, timeout=30)
    response.raise_for_status()
    with ZipFile(io.BytesIO(response.content)) as archive:
        version = json.loads(archive.read("manifest.json"))["version"]
        journals = json.loads(archive.read("data/journals.json"))
    if journals["schemaVersion"] != 1:
        raise ValueError("期刊数据格式已变化")
    rows = [
        {k: r[k] for k in ("name", "abbrs", "issns", "scu")}
        for r in journals["records"]
        if r.get("scu")
    ]
    if not rows or not all(
        r["scu"].get("grade") in ("A", "A-", "B", "C", "D", "E")
        and isinstance(r["scu"].get("field"), str)
        and r["scu"].get("page")
        for r in rows
    ):
        raise ValueError("请核对川大分级数据")
    path = Path(__file__).resolve().parents[1] / "data/db/scu-ranks.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(dict(version=version, records=rows), ensure_ascii=False), "utf8"
    )
    temp.replace(path)
    print(version, len(rows), path)


if __name__ == "__main__":
    main()
