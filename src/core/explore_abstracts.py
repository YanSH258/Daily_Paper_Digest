"""DOI enrichment independent of ranking, scoring, publication and Zotero."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from hashlib import sha256
import json
import logging
import re
import threading

from bs4 import BeautifulSoup
import requests

from core import explore_ai
from core.rate_limiter import get_domain_limiter

log = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS explore_abstracts(
    key TEXT PRIMARY KEY, original TEXT NOT NULL, source TEXT, url TEXT,
    fetched TEXT, errors TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS explore_abstract_translations(
    key TEXT, digest TEXT, translated TEXT NOT NULL, model TEXT, created TEXT,
    PRIMARY KEY(key,digest));
"""


def now():
    return datetime.now().isoformat(timespec="seconds")


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _acquire(url):
    """走项目共享的域名限速；调用方把 ValueError 记为该来源本次失败。"""
    if not get_domain_limiter().acquire(url, timeout=8):
        raise ValueError("本地请求限流")


def europe_pmc(dois):
    # Only public identifiers, never search text, private notes, or API credentials.
    ids = [d for d in dois if re.fullmatch(r"10\.\d{4,9}/[-a-z0-9._;()/]+", d)]
    if not ids:
        return {}
    _acquire("https://www.ebi.ac.uk/europepmc/webservices/rest/search")
    response = requests.get(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={
            "format": "json",
            "resultType": "core",
            "pageSize": 100,
            "query": " OR ".join(f'DOI:"{doi}"' for doi in ids),
        },
        timeout=12,
    )
    response.raise_for_status()
    out = {}
    for r in response.json()["resultList"]["result"]:
        doi = (r.get("doi") or "").lower()
        if doi not in ids or not r.get("abstractText") or r.get("isRetracted") == "Y":
            continue
        soup = BeautifulSoup(r["abstractText"], "html.parser")
        for heading in soup.select("h4, h3, p"):
            heading.insert_before("\n")
            heading.insert_after("\n")
        abstract = soup.get_text().strip()
        if abstract:
            out[doi] = dict(
                abstract=abstract,
                abstract_source="Europe PMC",
                abstract_url=f"https://europepmc.org/article/{r['source']}/{r['id']}",
            )
    return out


def enrich(db, paper, created):
    key = paper["key"]
    original = (paper.get("abstract") or "").strip()
    cached = db.execute(
        "SELECT * FROM explore_abstracts WHERE key=?", (key,)
    ).fetchone()
    if not original and cached:
        original = cached["original"]
        paper.update(
            abstract_source=cached["source"],
            abstract_url=cached["url"],
            abstract_date=cached["fetched"],
            abstract_errors=json.loads(cached["errors"]),
        )
    if original:
        paper["abstract"] = original
        paper.setdefault(
            "abstract_source", "原检索记录 · " + " / ".join(paper.get("sources", []))
        )
        paper.setdefault("abstract_date", created)
        paper.setdefault("abstract_url", paper.get("url") or "")
        t = db.execute(
            "SELECT * FROM explore_abstract_translations WHERE key=? AND digest=?",
            (key, digest(original)),
        ).fetchone()
        if t:
            paper.update(
                abstract_zh=t["translated"],
                abstract_model=t["model"],
                abstract_zh_date=t["created"],
            )
    else:
        paper["abstract"] = ""
        if not paper.get("doi"):
            paper["abstract_errors"] = ["缺少 DOI，无法精确补查"]


def translate(connection, config, papers):
    results = []
    failures = []
    for p in papers:
        if not p.get("abstract"):
            failures.append("缺少原文摘要")
            continue
        if not p.get("abstract_zh"):
            try:
                text = explore_ai.translate_abstract(config, p)
            except (RuntimeError, ValueError) as exc:
                failures.append(str(exc))
                break
            with connection() as db:
                db.execute(
                    "INSERT OR IGNORE INTO explore_abstract_translations VALUES(?,?,?,?,?)",
                    (
                        p["key"],
                        digest(p["abstract"]),
                        text,
                        explore_ai.model_name(config),
                        now(),
                    ),
                )
                enrich(db, p, "")
        results.append(
            {
                k: p.get(k)
                for k in ("key", "abstract_zh", "abstract_model", "abstract_zh_date")
            }
        )
    if not results:
        raise ValueError(failures[0])
    message = f"已取得 {len(results)} 篇译文"
    if failures:
        message += "，部分未完成：" + failures[0]
    return dict(ok=True, translations=results, message=message)


class AbstractJobs:
    def __init__(self, owner):
        self.owner = owner
        self.lock = threading.Lock()
        self.jobs = {}
        self.queue = threading.Semaphore(2)

    def status(self, eid, version):
        with self.lock:
            return dict(self.jobs.get((eid, version), {}))

    def start(self, eid, version, papers, config):
        pending = [p for p in papers if not p.get("abstract") and p.get("doi")]
        if not pending:
            return dict(ok=True, message="没有可按 DOI 补查的缺失摘要")
        job_id = (eid, version)
        with self.lock:
            if self.jobs.get(job_id, {}).get("running"):
                raise ValueError("该版本正在补查，请等待完成")
            job = self.jobs[job_id] = dict(
                running=True, total=len(pending), done=0, found=0, message="等待补查"
            )
            old = [k for k, v in self.jobs.items() if not v["running"]]
            for k in old[:-50]:
                del self.jobs[k]
        threading.Thread(
            target=self._run, args=(job_id, job, pending, config), daemon=True
        ).start()
        return dict(ok=True, message="已开始补查摘要")

    def _active(self, job_id):
        if self.owner.stopped.is_set() or self.owner.ctx.config.get("web", {}).get(
            "readonly"
        ):
            return False
        with self.owner.connection() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM explore_versions WHERE eid=? AND version=?", job_id
                ).fetchone()
            )

    def _save(self, job, p, entry):
        text = (entry.get("abstract") or "").strip()
        errors = [] if text else entry.get("errors") or ["所查来源未提供可核验摘要"]
        with self.owner.connection() as db:
            db.execute(
                """INSERT INTO explore_abstracts VALUES(?,?,?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET original=excluded.original, source=excluded.source,
                url=excluded.url, fetched=excluded.fetched, errors=excluded.errors
                WHERE explore_abstracts.original=''""",
                (
                    p["key"],
                    text,
                    entry.get("abstract_source", ""),
                    entry.get("abstract_url", ""),
                    now(),
                    json.dumps(errors, ensure_ascii=False),
                ),
            )
        with self.lock:
            job["done"] += 1
            job["found"] += int(bool(text))

    def _run(self, job_id, job, papers, config):
        message = "补查已中止，可重试"
        try:
            from core import abstract_sources, abstract_web

            with self.queue:
                for start in range(0, len(papers), 20):
                    if not self._active(job_id):
                        return
                    batch = papers[start : start + 20]
                    with self.lock:
                        job["message"] = "正在按 DOI 查询文献数据库"
                    try:
                        records = abstract_sources.lookup(batch, config)
                    except Exception as exc:
                        log.warning("摘要数据库查询失败 (%s)", type(exc).__name__)
                        records = {
                            p["doi"]: {"errors": ["元数据服务暂不可用"]} for p in batch
                        }
                    remaining = [
                        p["doi"]
                        for p in batch
                        if not records.get(p["doi"], {}).get("abstract")
                        and "OpenAlex 已撤稿"
                        not in records.get(p["doi"], {}).get("errors", [])
                    ]
                    for name, fetch, size in (
                        ("Europe PMC", europe_pmc, 20),
                        ("OpenAIRE", openaire, 10),
                    ):
                        remaining = [
                            d
                            for d in remaining
                            if not records.get(d, {}).get("abstract")
                        ]
                        for pos in range(0, len(remaining), size):
                            chunk = remaining[pos : pos + size]
                            try:
                                records.update(fetch(chunk))
                            except (
                                requests.RequestException,
                                KeyError,
                                ValueError,
                                AttributeError,
                                TypeError,
                            ):
                                for doi in chunk:
                                    records.setdefault(doi, {}).setdefault(
                                        "errors", []
                                    ).append(f"{name} 请求失败")
                    if not self._active(job_id):
                        return
                    pending = []
                    for p in batch:
                        entry = records.get(p["doi"], {})
                        if entry.get("abstract") or "OpenAlex 已撤稿" in entry.get(
                            "errors", []
                        ):
                            self._save(job, p, entry)
                        else:
                            pending.append((p, entry))
                    with self.lock:
                        job["message"] = "正在核对出版页面及开放 PDF"
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        futures = {
                            pool.submit(
                                abstract_web.lookup, p, entry.get("oa_pdf") or ""
                            ): (p, entry)
                            for p, entry in pending
                        }
                        for future in as_completed(futures):
                            if not self._active(job_id):
                                return
                            p, entry = futures[future]
                            try:
                                web = future.result()
                            except Exception:
                                web = {"errors": ["网页或 PDF 暂不可用"]}
                            web["errors"] = entry.get("errors", []) + web.get(
                                "errors", []
                            )
                            self._save(job, p, web)
                message = f"补回 {job['found']} 篇，仍缺 {job['total']-job['found']} 篇"
        except Exception as exc:
            log.warning("摘要补查未完成 (%s)", type(exc).__name__)
        finally:
            with self.lock:
                job.update(running=False, message=message)


def openaire(dois):
    """Accept only unambiguous DOI matches, excluding merged preprint records."""
    ids = [d for d in dois if re.fullmatch(r"10\.\d{4,9}/[-a-z0-9._;()/]+", d)]
    if not ids:
        return {}
    url = "https://api.openaire.eu/search/publications"
    _acquire(url)
    response = requests.get(
        url, params={"doi": ",".join(ids), "format": "json", "size": 20}, timeout=15
    )
    response.raise_for_status()
    records = response.json()["response"].get("results") or {}

    def many(value):
        return value if isinstance(value, list) else [value] if value else []

    out = {}
    for row in many(records.get("result")):
        data = row["metadata"]["oaf:entity"]["oaf:result"]
        pids = {
            p["$"].lower() for p in many(data.get("pid")) if p.get("@classid") == "doi"
        }
        if len(pids) != 1 or not pids.intersection(ids):
            continue
        doi = pids.pop()
        for description in many(data.get("description")):
            value = BeautifulSoup(description.get("$") or "", "html.parser").get_text(
                " ", strip=True
            )
            if (
                len(value) < 200
                or value.endswith(("...", "…"))
                or re.match(
                    r"^(?:funding|copyright|supplementary|this dataset|acknowledg)",
                    value,
                    re.I,
                )
            ):
                continue
            out[doi] = dict(
                abstract=value,
                abstract_source="OpenAIRE · 文献描述",
                abstract_url=f"{url}?doi={doi}&format=json",
            )
            break
    return out
