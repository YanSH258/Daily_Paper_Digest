"""Read-only admission preview and explicit, backed-up state apply/restore."""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests

from processing import admission_decision

FIELDS = ('processing_status', 'processing_reason', 'admitted_at', 'queued_at', 'date_source')


def _connect(path, writable=False):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + ('?mode=rw' if writable else '?mode=ro'), uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _columns(conn, table):
    return {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}


def _rows(conn):
    columns = _columns(conn, 'articles')
    wanted = ('id', 'pub_date', 'date_source', 'pub_date_source', 'processing_status',
              'processing_reason', 'admitted_at', 'queued_at', 'score_status', 'processed')
    selected = [c for c in wanted if c in columns]
    if 'id' not in selected:
        raise ValueError('articles table is unavailable')
    rows = [dict(r) for r in conn.execute('SELECT ' + ','.join(selected) + ' FROM articles ORDER BY id')]
    flags = {r['id']: {} for r in rows}
    for field in ('starred', 'note', 'tags'):
        if field in columns:
            for row in conn.execute(f"SELECT id FROM articles WHERE COALESCE({field}, '') NOT IN ('', '0', 0)"):
                flags[row[0]][field] = True
    for table in ('chat_messages', 'highlights', 'topic_papers', 'digest_entries', 'digest_items'):
        if 'article_id' in _columns(conn, table):
            for row in conn.execute(f'SELECT DISTINCT article_id FROM {table}'):
                if row[0] in flags:
                    flags[row[0]][table] = True
    for row in rows:
        row['relations'] = flags[row['id']]
    return rows


def _plan(conn, run_date, config):
    decisions = []
    for row in _rows(conn):
        status = row.get('processing_status') or 'unreviewed'
        if row.get('score_status') in ('ok', 'success') or row.get('processed'):
            decision = {'decision': 'preserve_scored', 'reason': '已有处理结果，保持不变'}
        elif status != 'unreviewed':
            decision = {'decision': status, 'reason': row.get('processing_reason') or '已有准入记录，保持不变'}
        else:
            decision = admission_decision(row, run_date, config)
        decisions.append({'id': row['id'], **decision, 'will_change': status == 'unreviewed' and decision['decision'] != 'preserve_scored',
                          'relations': row['relations'], 'user_related': bool(row['relations'])})
    return {'decisions': decisions, 'counts': dict(Counter(r['decision'] for r in decisions)),
            'change_count': sum(r['will_change'] for r in decisions)}


def preview(db, run_date, timezone_name='Asia/Shanghai', days=3):
    conn = _connect(db)
    try:
        return _plan(conn, run_date, {'scheduler': {'timezone': timezone_name}, 'fetcher': {'date_filter_days': days}})
    finally:
        conn.close()


def _backup(conn, path):
    target = Path(path).with_name(Path(path).stem + '.backlog-' + uuid.uuid4().hex + '.db')
    dest = sqlite3.connect(str(target))
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return str(target)


def _ensure_fields(conn):
    columns = _columns(conn, 'articles')
    for field in FIELDS:
        if field not in columns:
            definition = "TEXT DEFAULT 'unreviewed'" if field == 'processing_status' else 'TEXT'
            conn.execute(f'ALTER TABLE articles ADD COLUMN {field} {definition}')


def apply(db, run_date, timezone_name='Asia/Shanghai', days=3):
    conn = _connect(db, writable=True)
    try:
        config = {'scheduler': {'timezone': timezone_name}, 'fetcher': {'date_filter_days': days}}
        # Validate before creating any backup or changing the schema.
        admission_decision({}, run_date, config)
        backup_path = _backup(conn, db)
        batch = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        conn.execute('BEGIN IMMEDIATE')
        _ensure_fields(conn)
        plan = _plan(conn, run_date, config)
        conn.execute('CREATE TABLE IF NOT EXISTS backlog_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, date_str TEXT, backup_path TEXT NOT NULL, records_json TEXT NOT NULL)')
        records = []
        for item in plan['decisions']:
            if not item['will_change']:
                continue
            old = dict(conn.execute('SELECT ' + ','.join(FIELDS) + ' FROM articles WHERE id=?', (item['id'],)).fetchone())
            new = dict(old, processing_status=item['decision'], processing_reason=item['reason'],
                       admitted_at=now, queued_at=now if item['decision'] == 'eligible' else old['queued_at'],
                       date_source=item.get('date_source'))
            conn.execute('UPDATE articles SET ' + ','.join(f'{f}=?' for f in FIELDS) + ' WHERE id=?',
                         [new[f] for f in FIELDS] + [item['id']])
            records.append({'id': item['id'], 'old': old, 'new': new})
        conn.execute('INSERT INTO backlog_batches VALUES(?,?,?,?,?)', (batch, now, run_date, backup_path, json.dumps(records)))
        conn.commit()
        return {'batch_id': batch, 'backup_path': backup_path, 'changed': len(records)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def restore(db, batch_id):
    conn = _connect(db, writable=True)
    try:
        _backup(conn, db)
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT records_json FROM backlog_batches WHERE batch_id=?', (batch_id,)).fetchone()
        if row is None:
            raise ValueError('unknown migration batch')
        restored = 0
        columns = _columns(conn, 'articles')
        guard = " AND COALESCE(score_status,'') NOT IN ('ok','success')" if 'score_status' in columns else ''
        guard += ' AND COALESCE(processed,0)=0' if 'processed' in columns else ''
        for record in json.loads(row[0]):
            fields = list(FIELDS) + (['pub_date'] if 'pub_date' in record.get('old', {}) else [])
            cur = conn.execute('UPDATE articles SET ' + ','.join(f'{f}=?' for f in fields) +
                               ' WHERE id=? AND ' + ' AND '.join(f'{f} IS ?' for f in fields) + guard,
                               [record['old'][f] for f in fields] + [record['id']] + [record['new'][f] for f in fields])
            restored += cur.rowcount
        conn.commit()
        return restored
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _crossref_date(doi, mailto, timeout=15):
    """Fallback date lookup via Crossref (polite pool via UA mailto)."""
    try:
        response = requests.get(f"https://api.crossref.org/works/{doi}",
                                headers={"User-Agent": f"Daily-Paper-Digest/0.1 (mailto:{mailto})"},
                                timeout=timeout)
        if response.status_code != 200:
            return None, None
        message = response.json().get("message", {})
        for field in ("published-online", "published-print", "issued"):
            parts = (message.get(field) or {}).get("date-parts") or []
            if parts and parts[0] and len(parts[0]) == 3:
                y, m, d = parts[0]
                return f"{y:04d}-{m:02d}-{d:02d}", "crossref_" + field
        return None, None
    except Exception:
        return None, None


def fix_dates(db, run_date, timezone_name="Asia/Shanghai", days=3, limit=100,
              email="", api_key="", crossref=True, backlog_score=False,
              after_id=0, until_id=None):
    """Verify quarantined (needs_date) articles by DOI metadata lookup.

    OpenAlex singleton first (1 credit each), Crossref as fallback. Resolved
    dates are written back and the article is re-admitted under the same
    window rules; unresolved ones stay quarantined.
    """
    from integrations import openalex as oa
    oa.set_polite_email(email or "your@email.com")
    oa.set_api_key(api_key)
    config = {"scheduler": {"timezone": timezone_name}, "fetcher": {"date_filter_days": days}}
    conn = _connect(db, writable=True)
    stats = {"checked": 0, "resolved": 0, "eligible": 0, "outside_window": 0,
             "invalid_date": 0, "unresolved": 0, "skipped_user_or_scored": 0}
    backup_path = None
    records = []
    try:
        if backlog_score:
            backup_path = _backup(conn, db)
            conn.execute("CREATE TABLE IF NOT EXISTS backlog_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, date_str TEXT, backup_path TEXT NOT NULL, records_json TEXT NOT NULL)")
        sql = ("SELECT id, doi FROM articles WHERE processing_status='needs_date' "
               "AND doi IS NOT NULL AND trim(doi) != '' "
               "AND COALESCE(score_status,'') NOT IN ('ok','success') AND COALESCE(processed,0)=0 "
               "AND id > ?")
        params = [int(after_id)]
        if until_id is not None:
            sql += " AND id <= ?"
            params.append(int(until_id))
        sql += " ORDER BY id LIMIT ?"
        params.append(int(limit))
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            doi = row["doi"].strip()
            stats["checked"] += 1
            if oa.is_cooling_down():
                oa._wait_cooldown()
            source = "openalex_doi_lookup"
            work = oa.get_work_by_doi(doi)
            pub = (work or {}).get("pub_date") or ""
            if not pub:
                if crossref:
                    time.sleep(1.0)  # Crossref polite interval
                    pub, source = _crossref_date(doi, email or "your@email.com")
            if not pub:
                stats["unresolved"] += 1
                continue
            current = conn.execute(
                "SELECT processing_status, score_status, processed FROM articles WHERE id=?",
                (row["id"],)).fetchone()
            if not current or current["processing_status"] != "needs_date" \
                    or current["score_status"] in ("ok", "success") or current["processed"]:
                stats["skipped_user_or_scored"] += 1
                continue
            decision = admission_decision({"pub_date": pub, "date_source": source}, run_date, config)
            new_status = decision["decision"]
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if backlog_score and new_status in ("eligible", "outside_window"):
                new_status = "eligible"
                reason = "backlog_score"
                queued_at = now
            elif new_status == "invalid_date":
                reason = decision["reason"]
                queued_at = None
            else:
                reason = f"date verified: {decision['reason']} ({source})"
                queued_at = None
            old = dict(conn.execute(
                "SELECT processing_status, processing_reason, admitted_at, queued_at, date_source, pub_date "
                "FROM articles WHERE id=?", (row["id"],)).fetchone())
            fields = "pub_date=?, processing_status=?, processing_reason=?, date_source=?, admitted_at=COALESCE(admitted_at, ?)"
            values = [decision.get("publication_date") or pub, new_status, reason, source, now]
            if backlog_score:
                fields += ", queued_at=?"
                values.append(queued_at)
            values.append(row["id"])
            conn.execute("UPDATE articles SET " + fields + " WHERE id=?", values)
            stats["resolved"] += 1
            stats[new_status] = stats.get(new_status, 0) + 1
            if backlog_score:
                records.append({"id": row["id"], "old": old,
                                "new": dict(old, pub_date=decision.get("publication_date") or pub,
                                            processing_status=new_status, processing_reason=reason,
                                            date_source=source, queued_at=queued_at)})
        if backlog_score and records:
            batch = uuid.uuid4().hex
            conn.execute("INSERT INTO backlog_batches VALUES(?,?,?,?,?)",
                         (batch, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          run_date, backup_path, json.dumps(records, ensure_ascii=False)))
            stats["batch_id"] = batch
        conn.commit()
        stats["backup_path"] = backup_path
        return stats
    finally:
        conn.close()



def _fetch_feed(url: str, timeout: int = 20):
    """Fetch one public RSS/Atom feed for a backlog date repair."""
    import feedparser
    response = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": "Daily-Paper-Digest/0.1 (backlog date repair)"},
    )
    response.raise_for_status()
    return feedparser.parse(response.content)


def _normal_url(value) -> str:
    text = str(value or "").strip()
    return text.split("#", 1)[0]


def _doi_key(value) -> str:
    text = str(value or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.rstrip(".,;)")


def _entry_index(entries):
    """Index feed entries by URL and DOI; first occurrence wins."""
    from fetchers.feed_dates import publication_date
    by_url, by_doi = {}, {}
    for entry in entries:
        raw, source = publication_date(entry)
        if not raw:
            continue
        for key in (entry.get("link"), entry.get("id")):
            url = _normal_url(key)
            if url:
                by_url.setdefault(url, (raw, source))
                by_url.setdefault(url.split("?", 1)[0], (raw, source))
        doi = _doi_key(entry.get("prism_doi") or entry.get("doi"))
        if not doi:
            import re
            text = " ".join(str(entry.get(k) or "") for k in ("dc_identifier", "id", "link", "summary"))
            match = re.search(r"10\.\d{4,9}/[^\s\"<>]+", text, re.IGNORECASE)
            if match:
                doi = _doi_key(match.group(0))
        if doi:
            by_doi.setdefault(doi, (raw, source))
    return by_url, by_doi


def _feed_date_plan(conn, run_date, config, timeout=20):
    """Build a read-only plan for needs_date rows that the current feeds can date."""
    journals = [dict(r) for r in conn.execute(
        "SELECT id, name, rss FROM journals WHERE enabled=1 "
        "AND COALESCE(source_type,'rss')='rss' AND rss IS NOT NULL AND trim(rss)<>''"
    )]
    by_url, by_doi, feed_errors = {}, {}, []
    for journal in journals:
        try:
            feed = _fetch_feed(journal["rss"], timeout=timeout)
            url_index, doi_index = _entry_index(feed.entries)
            by_url.update(url_index)
            by_doi.update(doi_index)
        except Exception as exc:  # noqa: BLE001 - one bad feed must not stop the repair
            feed_errors.append({"journal": journal.get("name"), "url": journal.get("rss"),
                                "error": str(exc)[:300]})

    rows = [dict(r) for r in conn.execute(
        "SELECT id, title, url, doi FROM articles WHERE processing_status='needs_date' "
        "AND COALESCE(score_status,'') NOT IN ('ok','success') AND COALESCE(processed,0)=0 ORDER BY id"
    )]
    decisions = []
    for row in rows:
        url = _normal_url(row.get("url"))
        hit = by_url.get(url) or by_url.get(url.split("?", 1)[0]) if url else None
        if not hit:
            doi = _doi_key(row.get("doi"))
            if doi:
                hit = by_doi.get(doi)
        if not hit:
            decisions.append({"id": row["id"], "title": row["title"], "url": row.get("url"),
                              "action": "unmatched"})
            continue
        raw, source = hit
        decision = admission_decision({"pub_date": raw, "date_source": source}, run_date, config)
        # A complete date outside the daily window is still valid for a backlog score.
        if decision["decision"] in ("eligible", "outside_window"):
            action = "score_backlog"
        elif decision["decision"] == "invalid_date":
            action = "invalid_date"
        else:
            action = "needs_date"
        decisions.append({
            "id": row["id"], "title": row["title"], "url": row.get("url"),
            "pub_date": decision.get("publication_date") or raw, "date_source": source,
            "action": action, "reason": decision.get("reason"),
        })
    return {"decisions": decisions, "feed_errors": feed_errors,
            "journals": len(journals), "checked": len(rows)}


def preview_feed_dates(db, run_date, timezone_name="Asia/Shanghai", days=3, timeout=20):
    """Read-only preview: how many feeds/rows can be dated without touching the DB."""
    conn = _connect(db)
    try:
        config = {"scheduler": {"timezone": timezone_name}, "fetcher": {"date_filter_days": days}}
        plan = _feed_date_plan(conn, run_date, config, timeout=timeout)
    finally:
        conn.close()
    counts = Counter(d["action"] for d in plan["decisions"])
    examples = [d for d in plan["decisions"] if d["action"] != "unmatched"][:12]
    return {"checked": plan["checked"], "journals": plan["journals"],
            "counts": dict(counts), "feed_errors": plan["feed_errors"],
            "examples": examples}


def apply_feed_dates(db, run_date, timezone_name="Asia/Shanghai", days=3, timeout=20):
    """Back up, then apply feed-resolved dates; full dates become backlog scoring rows.

    Only needs_date, unscored, unprocessed rows are touched. Old dates are admitted
    for backlog scoring deliberately; future/invalid dates stay quarantined.
    """
    conn = _connect(db, writable=True)
    try:
        config = {"scheduler": {"timezone": timezone_name}, "fetcher": {"date_filter_days": days}}
        plan = _feed_date_plan(conn, run_date, config, timeout=timeout)
        actionable = [d for d in plan["decisions"] if d["action"] in ("score_backlog", "invalid_date")]
        if not actionable:
            return {"changed": 0, "counts": dict(Counter(d["action"] for d in plan["decisions"])),
                    "feed_errors": plan["feed_errors"], "backup_path": None}
        backup_path = _backup(conn, db)
        batch = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS backlog_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, date_str TEXT, backup_path TEXT NOT NULL, records_json TEXT NOT NULL)")
        records = []
        for item in actionable:
            old = dict(conn.execute(
                "SELECT processing_status, processing_reason, admitted_at, queued_at, date_source, pub_date "
                "FROM articles WHERE id=?", (item["id"],)).fetchone())
            if item["action"] == "score_backlog":
                new = dict(old, processing_status="eligible", processing_reason="backlog_score",
                           admitted_at=now, queued_at=now, date_source=item["date_source"],
                           pub_date=item["pub_date"])
            else:
                new = dict(old, processing_status="invalid_date",
                           processing_reason=item.get("reason") or "invalid_date",
                           date_source=item["date_source"], pub_date=item["pub_date"])
            set_parts = ["processing_status=?", "processing_reason=?", "admitted_at=?",
                         "queued_at=?", "date_source=?", "pub_date=?"]
            values = [new["processing_status"], new["processing_reason"], new["admitted_at"],
                      new["queued_at"], new["date_source"], new["pub_date"]]
            if "updated_at" in _columns(conn, "articles"):
                set_parts.append("updated_at=?")
                values.append(datetime.now().isoformat(timespec="seconds"))
            values.append(item["id"])
            cur = conn.execute(
                "UPDATE articles SET " + ", ".join(set_parts) +
                " WHERE id=? AND processing_status='needs_date' "
                "AND COALESCE(score_status,'') NOT IN ('ok','success') AND COALESCE(processed,0)=0",
                values)
            if cur.rowcount:
                records.append({"id": item["id"], "old": old, "new": new})
        conn.execute("INSERT INTO backlog_batches VALUES(?,?,?,?,?)",
                     (batch, now, run_date, backup_path, json.dumps(records, ensure_ascii=False)))
        conn.commit()
        return {"batch_id": batch, "backup_path": backup_path, "changed": len(records),
                "counts": dict(Counter(d["action"] for d in plan["decisions"])),
                "feed_errors": plan["feed_errors"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def preview_score_backlog(db, limit=400):
    """Read-only count of eligible, unscored backlog rows and the scoring budget."""
    conn = _connect(db)
    try:
        total = int(conn.execute(
            "SELECT count(*) FROM articles WHERE processing_status='eligible' "
            "AND COALESCE(score_status,'') NOT IN ('ok','success') AND COALESCE(processed,0)=0"
        ).fetchone()[0])
        rows = [dict(r) for r in conn.execute(
            "SELECT id, title, journal, relevance, score_status FROM articles "
            "WHERE processing_status='eligible' AND COALESCE(score_status,'') NOT IN ('ok','success') "
            "AND COALESCE(processed,0)=0 ORDER BY COALESCE(queued_at, created_at), id LIMIT 8"
        )]
    finally:
        conn.close()
    return {"eligible_unscored": total, "batch_limit": int(limit),
            "batches_estimate": (total + int(limit) - 1) // int(limit) if total else 0,
            "examples": rows}


def score_backlog(db_path, config, limit=400, run_date=None, dry_run=False):
    """Score one budget-sized batch of already-admitted backlog rows.

    Score-only by design: successful rows are marked processed=1 so they do not
    enter the full-text/analysis queue. Failures keep score_status=failed and
    remain retryable. The daily pipeline is not run and no report/push occurs.
    """
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime as _dt
    import copy
    import threading
    from main import RunLock
    from core.analyzer import LLMAnalyzer, LLMRuntimeDependencyError, LLMQuotaExhaustedError, LLMError
    from core.db import Database

    limit = max(1, int(limit))
    cfg = copy.deepcopy(config)
    cfg.setdefault("processing", {})["max_score_articles_per_run"] = limit
    cfg.setdefault("database", {})["path"] = db_path
    run_date = run_date or _dt.now().date().isoformat()

    if dry_run:
        return preview_score_backlog(db_path, limit=limit)

    lock = RunLock(cfg)
    lock.acquire()
    db = Database(db_path, cfg)
    stats = {"selected": 0, "attempted": 0, "ok": 0, "failed": 0, "aborted": 0,
             "skipped": 0, "remaining": 0, "limit": limit}
    try:
        queue = db.get_processing_queue(cfg, run_date)
        selected = queue.get("selected") or []
        stats["selected"] = len(selected)
        stats["remaining"] = max(0, int(queue.get("score_queue_total", 0)) - len(selected))
        if not selected:
            return stats

        analyzer = LLMAnalyzer(cfg)
        feedback = db.get_feedback_examples()
        analyzer.set_feedback_examples(feedback.get("liked", []), feedback.get("disliked", []))

        deterministic = (LLMRuntimeDependencyError,)
        abort = False
        counter_lock = threading.Lock()
        results = [None] * len(selected)

        def score_one(pair):
            nonlocal abort
            index, article = pair
            if abort:
                return
            with counter_lock:
                stats["attempted"] += 1
            try:
                results[index] = analyzer.filter_relevance(article)
            except Exception as exc:  # noqa: BLE001 - one failure must not kill the batch
                results[index] = exc
                if isinstance(exc, deterministic) or (isinstance(exc, LLMError) and "API 客户端错误" in str(exc)) \
                        or (isinstance(exc, LLMQuotaExhaustedError) and "认证失败" in str(exc)):
                    abort = True
                    logging.getLogger(__name__).warning("确定性 LLM 错误，停止本批: %s", exc)

        concurrency = int(cfg.get("performance", {}).get("llm_concurrency", 3) or 3)
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
            list(executor.map(score_one, enumerate(selected)))

        for article, result in zip(selected, results):
            if result is None:
                stats["aborted"] += 1
                continue
            if isinstance(result, Exception):
                db.update_article_fields(
                    article["id"], score_status="failed",
                    score_error=str(result)[:500], processed=0,
                    processing_reason="backlog_score_failed",
                )
                stats["failed"] += 1
                continue
            ok = db.update_article_fields(
                article["id"],
                relevance=result["score"], relevance_reason=result["reason"],
                score_status="ok", score_error=None,
                score_model=result["model"], score_basis=result["basis"],
                score_prompt_version=result.get("prompt_version"),
                sim_prior=article.get("sim_prior"),
                processed=1, processing_reason="backlog_scored",
            )
            if ok:
                stats["ok"] += 1
            else:
                stats["failed"] += 1
        stats["usage"] = dict(getattr(analyzer, "usage", {}) or {})
        return stats
    finally:
        db.close()
        lock.release()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--date')
    parser.add_argument('--timezone', default='Asia/Shanghai')
    parser.add_argument('--days', type=int, default=3)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--restore')
    mode.add_argument('--fix-dates', action='store_true',
                      help='按 DOI 补查待核验文章的发表日期并重新准入')
    mode.add_argument('--fix-feed-dates', action='store_true',
                      help='预览：从当前 RSS 源补回待核验文章的日期')
    mode.add_argument('--fix-feed-dates-apply', action='store_true',
                      help='执行 RSS 日期补回（自动备份，可 restore）')
    mode.add_argument('--score-backlog-preview', action='store_true',
                      help='预览可评分的 eligible 存量及批次数')
    mode.add_argument('--score-backlog-apply', action='store_true',
                      help='对一批 eligible 存量补评分（不抓全文、不做深度解读）')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--score-limit', type=int, default=400)
    parser.add_argument('--feed-timeout', type=int, default=20)
    parser.add_argument('--config', default='config/config.yaml')
    parser.add_argument('--email', default='')
    parser.add_argument('--api-key', default='')
    parser.add_argument('--no-crossref', action='store_true')
    parser.add_argument('--after-id', type=int, default=0)
    parser.add_argument('--until-id', type=int, default=None)
    parser.add_argument('--backlog-score', action='store_true',
                        help='--fix-dates 时把窗口外完整日期也转为 backlog_score（补评分）')
    args = parser.parse_args(argv)
    if (not args.restore and not args.date) and not args.fix_dates \
            and not args.fix_feed_dates and not args.fix_feed_dates_apply \
            and not args.score_backlog_preview and not args.score_backlog_apply:
        parser.error('--date is required for preview/apply')
    if args.restore:
        result = {'restored': restore(args.db, args.restore)}
    elif args.fix_feed_dates:
        result = preview_feed_dates(args.db, args.date, args.timezone, args.days,
                                    timeout=args.feed_timeout)
    elif args.fix_feed_dates_apply:
        result = apply_feed_dates(args.db, args.date, args.timezone, args.days,
                                  timeout=args.feed_timeout)
    elif args.fix_dates:
        from main import load_config
        cfg = load_config(args.config)
        email = args.email or cfg.get("unpaywall_email", "")
        api_key = args.api_key or (cfg.get("openalex") or {}).get("api_key", "")
        result = fix_dates(args.db, args.date, args.timezone, args.days, args.limit,
                           email, api_key, crossref=not args.no_crossref,
                           backlog_score=args.backlog_score,
                           after_id=args.after_id, until_id=args.until_id)
    elif args.score_backlog_preview:
        result = preview_score_backlog(args.db, args.score_limit)
    elif args.score_backlog_apply:
        from main import load_config
        result = score_backlog(args.db, load_config(args.config), limit=args.score_limit,
                               run_date=args.date)
    elif args.apply:
        result = apply(args.db, args.date, args.timezone, args.days)
    else:
        result = preview(args.db, args.date, args.timezone, args.days)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
