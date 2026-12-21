"""Metadata-only abstract recovery. Match by DOI, never by response order."""

import os
import re
from urllib.parse import quote, urlsplit

import requests

from core.explore_search import _get
from core.rate_limiter import get_domain_limiter
from integrations import crossref, openalex


def _doi(value):
    text = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
        "",
        str(value or "").strip().lower(),
    )
    return text if re.fullmatch(r"10\.\d{4,9}/\S+", text) else ""


def _s2(dois):
    url = "https://api.semanticscholar.org/graph/v1/paper/batch"
    headers = {"User-Agent": "Daily-Paper-Digest/1.0"}
    if os.getenv("S2_API_KEY"):
        headers["x-api-key"] = os.environ["S2_API_KEY"]
    limiter = get_domain_limiter()
    if not limiter.acquire(url, timeout=8):
        raise ValueError("本地请求限流")
    with requests.post(
        url,
        params={"fields": "externalIds,abstract"},
        json={"ids": ["DOI:" + d for d in dois]},
        headers=headers,
        allow_redirects=False,
        timeout=(5, 16),
    ) as response:
        if response.status_code != 200:
            if response.status_code == 429:
                limiter.notify_throttled(url, 429)
            raise ValueError("HTTP %d" % response.status_code)
        return response.json()


def _records(source, dois, key):
    if source == "OpenAlex":
        return _get(
            "openalex",
            "",
            {
                "filter": "doi:" + "|".join(dois),
                "per_page": 100,
                "select": "doi,abstract_inverted_index,best_oa_location,locations,is_retracted",
            },
            key,
        )["results"]
    if source == "Crossref":
        if len(dois) == 1:
            return [_get("crossref", "/" + quote(dois[0], safe=""), {}, None)["message"]]
        return _get(
            "crossref",
            "",
            {
                "filter": ",".join("doi:" + d for d in dois),
                "select": "DOI,abstract",
                "rows": len(dois),
            },
            None,
        )["message"]["items"]
    return _s2(dois)


def _pdf(work):
    for location in [work.get("best_oa_location"), *(work.get("locations") or [])]:
        if not isinstance(location, dict) or not location.get("is_oa"):
            continue
        url = location.get("pdf_url") or ""
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname
            and not parts.username
            and not parts.password
        ):
            return url
    return ""


def _batch(source, batch, output, key):
    try:
        records = _records(source, batch, key)
        if not isinstance(records, list):
            raise ValueError()
    except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
        text = str(exc)
        error = (
            text
            if re.fullmatch(r"HTTP \d{3}|本地请求限流|连接失败或响应无效", text)
            else "查询失败"
        )
        for doi in batch:
            output[doi]["errors"].append(f"{source} {error}")
        return
    for record in records:
        if not isinstance(record, dict):
            continue
        ids = record.get("externalIds") if source == "Semantic Scholar" else record
        if not isinstance(ids, dict):
            continue
        doi = _doi(ids.get("doi") or ids.get("DOI"))
        if doi not in batch or output[doi]["abstract"]:
            continue
        entry = output[doi]
        try:
            if source == "OpenAlex":
                if record.get("is_retracted"):
                    entry["errors"].append("OpenAlex 已撤稿")
                    continue
                text = openalex._clean_abstract(record.get("abstract_inverted_index"))
                entry["oa_pdf"] = _pdf(record)
                url = "https://api.openalex.org/works/doi:" + quote(doi)
            elif source == "Crossref":
                text = crossref._normalize_item(record)["abstract"]
                url = "https://api.crossref.org/works/" + quote(doi)
            else:
                text = (record.get("abstract") or "").strip()
                url = (
                    "https://api.semanticscholar.org/graph/v1/paper/DOI:"
                    + quote(doi)
                    + "?fields=abstract"
                )
            if text and text.lower() not in {
                "abstract",
                "no abstract available",
                "n/a",
                "[removed]",
            }:
                entry.update(abstract=text, abstract_source=source, abstract_url=url)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            entry["errors"].append(f"{source} 响应格式错误")


def lookup(papers, config):
    """Return only candidates without abstracts. No storage or model calls."""
    output = {}
    for p in papers:
        doi = _doi(p.get("doi"))
        if doi and not (p.get("abstract") or "").strip():
            output[doi] = dict(
                abstract="", abstract_source="", abstract_url="", oa_pdf="", errors=[]
            )
    key = (config.get("openalex") or {}).get("api_key")
    for source in ("OpenAlex", "Crossref", "Semantic Scholar"):
        pending = [
            d
            for d, item in output.items()
            if not item["abstract"] and "OpenAlex 已撤稿" not in item["errors"]
        ]
        batch = []
        for doi in pending:
            if source == "OpenAlex" and re.search(r"[,|]", doi):
                continue
            if source == "Crossref" and "," in doi:
                _batch(source, [doi], output, key)
                continue
            if len(batch) >= 40 or sum(map(len, batch)) + len(doi) > 1400:
                _batch(source, batch, output, key)
                batch = []
            batch.append(doi)
        if batch:
            _batch(source, batch, output, key)
    return output
