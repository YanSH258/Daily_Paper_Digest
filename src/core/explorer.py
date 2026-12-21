"""Versioned searches. Only explicitly saved results enter the daily article store."""

import base64
import copy
import json
import logging
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timedelta

from core import explore_abstracts, explore_ai, explore_intent, explore_search
from utils.explore_ranks import annotate, name_key, ranks, scu_ranks
from core.db import _compute_title_hash

log = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS explorations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, params TEXT NOT NULL,
 created TEXT, updated TEXT, version INTEGER DEFAULT 0, status TEXT, error TEXT DEFAULT '',
 starred INTEGER DEFAULT 0, archived INTEGER DEFAULT 0, interval INTEGER DEFAULT 0,
 due TEXT, keywords TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS explore_versions(
 eid INTEGER REFERENCES explorations(id) ON DELETE CASCADE, version INTEGER,
 created TEXT, count INTEGER, added INTEGER, info TEXT, PRIMARY KEY(eid,version));
CREATE TABLE IF NOT EXISTS explore_hits(
 eid INTEGER, version INTEGER, key TEXT, rank INTEGER, paper TEXT, ai TEXT DEFAULT '{}',
 PRIMARY KEY(eid,version,key),
 FOREIGN KEY(eid,version) REFERENCES explore_versions(eid,version) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS explore_hit_key ON explore_hits(key);
CREATE TABLE IF NOT EXISTS explore_answers(
 eid INTEGER, version INTEGER, created TEXT, question TEXT, answer TEXT, model TEXT, selection TEXT,
 FOREIGN KEY(eid,version) REFERENCES explore_versions(eid,version) ON DELETE CASCADE);
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def stamp(days=0):
    return (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")


def params_for(data):
    mode = data.get("mode")
    query = str(data.get("query") or "").strip()
    if mode not in ("keyword", "research", "similar", "sentence") or not query or len(query) > 3000:
        raise ValueError("请输入有效的检索内容（最多 3000 字）")
    sources = data.get("sources", ["openalex", "crossref"])
    if (
        not isinstance(sources, list)
        or not sources
        or not set(sources) <= {"openalex", "crossref", "s2"}
    ):
        raise ValueError("请选择数据来源")
    limit = int(data.get("limit", 50))
    start, end = (int(data.get(k) or 0) for k in ("year_from", "year_to"))
    if (
        not 1 <= limit <= 200
        or (start and end and start > end)
        or any(y and not 1000 <= y <= 9999 for y in (start, end))
    ):
        raise ValueError("请检查年份和检索数量")
    kind = data.get("type") or ""
    if kind not in ("", "article", "review"):
        raise ValueError("无效文献类型")
    return dict(
        mode=mode,
        query=query,
        focus=str(data.get("focus") or "").strip()[:1000],
        year_from=start,
        year_to=end,
        limit=limit,
        sources=list(dict.fromkeys(sources)),
        type=kind,
        use_ai=mode == "sentence" or (mode == "research" and data.get("use_ai") is True),
    )


def article_row(db, p):
    if p.get("doi"):
        row = db.execute(
            "SELECT id,zotero_key,title_zh FROM articles WHERE doi=? COLLATE NOCASE",
            (p["doi"],),
        ).fetchone()
        if row:
            return row
    return db.execute(
        """SELECT id,zotero_key,title_zh FROM articles WHERE title_hash=?
                      AND (coalesce(doi,'')='' OR ?='')""",
        (_compute_title_hash(p["title"]), p.get("doi") or ""),
    ).fetchone()


class Explorer:
    def __init__(self, ctx):
        self.ctx = ctx
        self.slots = threading.BoundedSemaphore(3)
        self.library_lock = threading.Lock()
        self.stopped = threading.Event()
        self.abstracts = explore_abstracts.AbstractJobs(self)
        with self.connection() as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='explore_abstracts'"
            ).fetchone():
                ctx.db._backup_before_migration(db)
            db.executescript(SCHEMA + explore_abstracts.SCHEMA)
            db.execute("""UPDATE explorations SET status='error',error='服务重启，请重新检索'
                       WHERE status='running'""")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.ctx.db_path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def schedule(self):
        while not self.stopped.wait(60):
            if self.ctx.config.get("web", {}).get("readonly"):
                continue
            try:
                with self.connection() as db:
                    ids = [
                        r[0]
                        for r in db.execute(
                            """SELECT id FROM explorations WHERE
                        interval>0 AND archived=0 AND due<=? AND status!='running' ORDER BY due LIMIT 3""",
                            (stamp(),),
                        )
                    ]
                for eid in ids:
                    # 单个探索启动失败（如并发槽已满）只跳过它，不影响本轮其余到期的探索
                    try:
                        self.launch({}, eid, automatic=True)
                    except ValueError:
                        continue
            except Exception:
                log.error("文献探索定时检查失败")

    @staticmethod
    def item(db, eid):
        row = db.execute(
            """SELECT e.*,coalesce(v.count,0) AS count,coalesce(v.added,0) AS added
            FROM explorations e LEFT JOIN explore_versions v ON e.id=v.eid AND e.version=v.version
            WHERE e.id=?""",
            (eid,),
        ).fetchone()
        if not row:
            raise ValueError("找不到探索记录")
        item = dict(row)
        item.update(json.loads(item.pop("params")))
        for k in ("starred", "archived"):
            item[k] = bool(item[k])
        return item

    def highlights(self, date):
        """Surface newly discovered hits without enrolling them in the daily pipeline."""
        day = datetime.strptime(date, "%Y-%m-%d").date().isoformat()
        with self.connection() as db:
            rows = db.execute(
                """SELECT e.id,e.name,v.version,h.rank,h.paper,e.params
                FROM explorations e JOIN explore_versions v ON v.eid=e.id
                JOIN explore_hits h ON h.eid=v.eid AND h.version=v.version
                WHERE e.archived=0 AND e.interval>0 AND v.version>1 AND substr(v.created,1,10)=?
                ORDER BY v.created DESC,h.rank""",
                (day,),
            )
            hits = []
            for row in rows:
                threshold = json.loads(row["params"]).get("highlight")
                if threshold is None:
                    continue
                p = json.loads(row["paper"])
                if p["new"] and p["score"] >= threshold:
                    hits.append(
                        dict(
                            id=row["id"],
                            name=row["name"],
                            version=row["version"],
                            rank=row["rank"],
                            title=p["title"],
                            score=p["score"],
                        )
                    )
            return {"items": hits}

    def read(self, eid=0, version=0):
        model = explore_ai.model_name(self.ctx.config)
        with self.connection() as db:
            db.execute("BEGIN")
            if not eid:
                items = []
                for r in db.execute(
                    "SELECT id FROM explorations ORDER BY starred DESC,updated DESC,id DESC"
                ):
                    it = self.item(db, r[0])
                    counts = db.execute(
                        """SELECT count(*),count(nullif(a.zotero_key,'')) FROM explore_hits h
                        JOIN articles a ON a.doi=h.key COLLATE NOCASE OR
                          (substr(h.key,1,6)='title:' AND a.title_hash=substr(h.key,7))
                        WHERE h.eid=? AND h.version=?""",
                        (it["id"], it["version"]),
                    ).fetchone()
                    it.update(saved_count=counts[0], zotero_count=counts[1])
                    items.append(it)
                return dict(items=items, model=model)
            item = self.item(db, eid)
            version = version or item["version"]
            result = dict(
                item=item,
                model=model,
                version=version,
                papers=[],
                answers=[],
                versions=[],
                seed={},
                queries=[],
                warnings=[],
                total=0,
            )
            if not version:
                return result
            for row in db.execute(
                "SELECT * FROM explore_versions WHERE eid=? ORDER BY version DESC",
                (eid,),
            ):
                v = dict(row)
                info = json.loads(v.pop("info"))
                if v["version"] == version:
                    result.update(info)
                    version_created = v["created"]
                    result["abstract_job"] = self.abstracts.status(eid, version)
                result["versions"].append(v)
            if not any(v["version"] == version for v in result["versions"]):
                raise ValueError("该检索版本不存在")
            for r in db.execute(
                "SELECT * FROM explore_answers WHERE eid=? AND version=? ORDER BY rowid DESC",
                (eid, version),
            ):
                answer = dict(r)
                answer["keys"] = json.loads(answer.pop("selection"))
                result["answers"].append(answer)
            index = ranks(self.ctx.db_path)
            scu = scu_ranks(self.ctx.db_path)
            result["scu_available"] = bool(scu)
            metrics = {
                name_key(k): m
                for m in db.execute("SELECT * FROM journal_metrics")
                for k in (m["name"], m["full_name"])
                if k
            }
            for r in db.execute(
                "SELECT * FROM explore_hits WHERE eid=? AND version=? ORDER BY rank",
                (eid, version),
            ):
                p = {**json.loads(r["paper"]), **json.loads(r["ai"])}
                a = article_row(db, p)
                if not p.get("title_zh") and a and a["title_zh"]:
                    p.update(title_zh=a["title_zh"], title_model="本地文献库")
                if not p.get("title_zh"):
                    cached = db.execute(
                        """SELECT ai FROM explore_hits
                        WHERE key=? AND ai!='{}' AND json_extract(paper,'$.title')=?
                        AND length(json_extract(ai,'$.title_zh'))>0 ORDER BY rowid DESC LIMIT 1""",
                        (p["key"], p["title"]),
                    ).fetchone()
                    if cached:
                        saved = json.loads(cached[0])
                        p.update(
                            title_zh=saved["title_zh"],
                            title_model=saved.get("title_model") or saved.get("model"),
                        )
                p.update(
                    saved=bool(a),
                    article_id=a[0] if a else None,
                    zotero=bool(a and a[1]),
                    zotero_key=a[1] if a else None,
                )
                p["others"] = [
                    other[0]
                    for other in db.execute(
                        """SELECT DISTINCT e.name FROM
                    explorations e JOIN explore_hits h ON e.id=h.eid WHERE h.key=? AND h.eid!=?""",
                        (p["key"], eid),
                    )
                ]
                explore_abstracts.enrich(db, p, version_created)
                annotate(p, index, metrics, scu)
                result["papers"].append(p)
            return result

    def launch(self, data, eid=0, automatic=False):
        if not self.slots.acquire(blocking=False):
            raise ValueError("已有三项检索在运行，请稍后再试")
        try:
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if eid:
                    old = self.item(db, eid)
                    if old["status"] == "running":
                        raise ValueError("检索正在进行中")
                    if automatic and (
                        old["archived"] or not old["interval"] or old["due"] > stamp()
                    ):
                        raise ValueError("追踪计划已调整")
                    db.execute(
                        "UPDATE explorations SET status='running',error='' WHERE id=?",
                        (eid,),
                    )
                else:
                    params = params_for(data)
                    name = (
                        str(data.get("name") or "").strip()[:180]
                        or params["query"][:80]
                    )
                    eid = db.execute(
                        """INSERT INTO explorations(name,params,created,updated,status)
                        VALUES(?,?,?,?,'running')""",
                        (name, dump(params), stamp(), stamp()),
                    ).lastrowid
                item = self.item(db, eid)
            threading.Thread(
                target=self.run,
                args=(item, copy.deepcopy(self.ctx.config), automatic),
                daemon=True,
            ).start()
        except Exception:
            self.slots.release()
            raise
        return dict(ok=True, id=eid, status="running")

    def run(self, item, config, automatic):
        eid = item["id"]
        try:
            params = params_for(item)
            words = item["keywords"]
            rule = None
            if params["mode"] == "sentence":
                if automatic and not words:
                    raise ValueError("尚无英文检索计划，请手动更新一次")
                rule = json.loads(words) if words else explore_intent.plan(config,item["query"])
                words = dump(rule)
            elif params["use_ai"] and not words:
                if automatic:
                    raise ValueError("尚无生成的检索词，请手动更新一次")
                words = explore_ai.keywords(config, item["query"])
            params.update(
                keywords=words,
                openalex_api_key=(config.get("openalex") or {}).get("api_key", ""),
            )
            if rule:
                explore_intent.prepare(params, rule)
            result = explore_search.search(params)
            if rule:
                explore_intent.screen(result, rule, self.ctx.db_path)
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                current = self.item(db, eid)
                version = current["version"] + 1
                previous = {
                    r[0]
                    for r in db.execute(
                        "SELECT DISTINCT key FROM explore_hits WHERE eid=?", (eid,)
                    )
                }
                papers = {}
                for p in result["papers"]:
                    key = (
                        p.get("doi") or ""
                    ).lower().strip() or "title:" + _compute_title_hash(p["title"])
                    if key not in papers:
                        papers[key] = dict(
                            p, key=key, rank=len(papers) + 1, new=key not in previous
                        )
                info = {
                    k: result[k]
                    for k in ("seed", "warnings", "queries", "total", "intent", "matched")
                    if k in result
                }
                info.setdefault("total", len(papers))
                added = len(set(papers) - previous)
                db.execute(
                    "INSERT INTO explore_versions VALUES(?,?,?,?,?,?)",
                    (eid, version, stamp(), len(papers), added, dump(info)),
                )
                for k, p in papers.items():
                    db.execute(
                        """INSERT INTO explore_hits VALUES(?,?,?,?,?,coalesce((SELECT ai
                        FROM explore_hits WHERE eid=? AND key=? AND ai!='{}' ORDER BY version DESC LIMIT 1),'{}'))""",
                        (eid, version, k, p["rank"], dump(p), eid, k),
                    )
                db.execute(
                    """UPDATE explorations SET version=?,status='ready',updated=?,due=?,keywords=?
                            WHERE id=?""",
                    (version, stamp(), stamp(current["interval"]), words, eid),
                )
            try:
                if any(p.get("doi") and not p.get("abstract") for p in papers.values()):
                    self.abstracts.start(eid, version, self.read(eid, version)["papers"], config)
            except Exception as error:
                log.warning("探索 %s 摘要补查未启动 (%s)", eid, type(error).__name__)
        except Exception as exc:
            msg = (
                str(exc)[:400]
                if isinstance(exc, (ValueError, RuntimeError))
                else "检索失败，请检查来源及网络连接"
            )
            log.warning("探索 %s 未完成 (%s)", eid, type(exc).__name__)
            with self.connection() as db:
                db.execute(
                    """UPDATE explorations SET status='error',error=?,due=? WHERE id=?""",
                    (msg, stamp(1), eid),
                )
        finally:
            self.slots.release()

    def post(self, data):
        action = data.get("action")
        if action == "pdf":
            encoded = data.get("data")
            if not isinstance(encoded, str) or len(encoded) > 20 * 1024 * 1024:
                raise ValueError("请选择 15 MiB 以内的 PDF")
            return dict(
                ok=True,
                doi=explore_search.pdf_doi(base64.b64decode(encoded, validate=True)),
            )
        if action == "zoteroCollections":
            from integrations.explore_zotero import list_collections
            return list_collections(copy.deepcopy(self.ctx.config))
        if action == "zoteroSyncStatus":
            from integrations.explore_zotero import check_desktop_sync
            return check_desktop_sync(copy.deepcopy(self.ctx.config), data.get("target"))
        if action == "create":
            return self.launch(data)
        eid = int(data.get("id") or 0)
        if not eid:
            raise ValueError("缺少探索编号")
        if action == "update":
            return self.launch({}, eid)
        if action in ("edit", "delete"):
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                item = self.item(db, eid)
                if action == "delete":
                    if item["status"] == "running":
                        raise ValueError("请在检索结束后删除")
                    db.execute("DELETE FROM explorations WHERE id=?", (eid,))
                else:
                    name = str(data.get("name", item["name"])).strip()
                    interval = int(data.get("interval", item["interval"]))
                    flags = [data.get(k, item[k]) for k in ("starred", "archived")]
                    if (
                        not name
                        or len(name) > 180
                        or interval not in (0, 1, 7, 30)
                        or not all(isinstance(x, bool) for x in flags)
                    ):
                        raise ValueError("请检查名称、收藏状态或更新间隔")
                    due = (
                        stamp(interval) if interval != item["interval"] else item["due"]
                    )
                    threshold = data.get("highlight", item.get("highlight"))
                    if threshold is not None and not 0 <= float(threshold) <= 10:
                        raise ValueError("精选分数必须在 0 至 10 之间")
                    params = params_for(item)
                    params["highlight"] = (
                        None if threshold is None else float(threshold)
                    )
                    db.execute(
                        "UPDATE explorations SET name=?,starred=?,archived=?,interval=?,due=?,params=? WHERE id=?",
                        (name, *flags, interval, due, dump(params), eid),
                    )
            return dict(
                ok=True, message="已删除探索记录" if action == "delete" else "已更新"
            )
        if action not in ("score", "ask", "save", "zotero", "translate", "abstracts", "translateAbstract"):
            raise ValueError("不支持的操作")
        keys = data.get("keys")
        limit = {"abstracts": 200, "translateAbstract": 3, "translate": 10, "ask": 20, "score": 20, "zotero": 50, "save": 200}[
            action
        ]
        if (
            not isinstance(keys, list)
            or not 1 <= len(keys) <= limit
            or not all(isinstance(k, str) for k in keys)
        ):
            raise ValueError(f"请选择 1 至 {limit} 篇论文")
        version = int(data.get("version") or 0)
        if version <= 0:
            raise ValueError("请指定检索版本")
        details = self.read(eid, version)
        selected = set(keys)
        papers = [p for p in details["papers"] if p["key"] in selected]
        if len(papers) != len(selected):
            raise ValueError("论文与检索版本不匹配，请刷新")
        config = copy.deepcopy(self.ctx.config)
        if action == "abstracts":
            return self.abstracts.start(eid, version, papers, config)
        if action == "translateAbstract":
            return explore_abstracts.translate(self.connection, config, papers)
        item = details["item"]
        query = " ".join(
            filter(
                None,
                [
                    item["query"],
                    item["focus"],
                    (details.get("seed") or {}).get("title"),
                ],
            )
        )
        if action == "ask":
            question = str(data.get("question") or "").strip()
            if not 1 <= len(question) <= 3000:
                raise ValueError("请输入 1 至 3000 字的问题")
            answer = explore_ai.ask(config, query, papers, question)
            with self.connection() as db:
                db.execute(
                    "INSERT INTO explore_answers VALUES(?,?,?,?,?,?,?)",
                    (
                        eid,
                        version,
                        stamp(),
                        question,
                        answer,
                        explore_ai.model_name(config),
                        dump(keys),
                    ),
                )
            return dict(ok=True, message="调研结果已保存")
        if action == "translate":
            pending = [p for p in papers if not p.get("title_zh")]
            if pending:
                translations = explore_ai.translate_titles(config, pending)
                if not translations:
                    raise ValueError("未取得有效的中文译名，请检查模型输出")
                with self.connection() as db:
                    for p in pending:
                        if p["rank"] in translations:
                            db.execute(
                                """UPDATE explore_hits SET ai=json_set(ai,
                                '$.title_zh',?,'$.title_model',?,'$.title_time',?)
                                WHERE eid=? AND version=? AND key=?
                                AND coalesce(json_extract(ai,'$.title_zh'),'')=''""",
                                (
                                    translations[p["rank"]],
                                    explore_ai.model_name(config),
                                    stamp(),
                                    eid,
                                    version,
                                    p["key"],
                                ),
                            )
            latest = self.read(eid, version)["papers"]
            return dict(
                ok=True,
                titles=[
                    {
                        k: p.get(k)
                        for k in ("key", "title_zh", "title_model", "title_time")
                    }
                    for p in latest
                    if p["key"] in selected and p.get("title_zh")
                ],
            )
        if action == "score":
            results = explore_ai.score(config, query, papers)
            errors = [r["error"] for r in results if r.get("error")]
            if len(errors) == len(papers):
                raise ValueError(errors[0])
            if len(results) != len(papers):
                raise ValueError("模型评分结果与论文数量不一致，请重试")
            with self.connection() as db:
                for p, r in zip(papers, results):
                    if not r.get("error"):
                        if p.get("title_zh"):
                            r.update(
                                title_zh=p["title_zh"],
                                title_model=p.get("title_model") or p.get("model"),
                                title_time=p.get("title_time"),
                            )
                        db.execute(
                            "UPDATE explore_hits SET ai=json_patch(ai,?) WHERE eid=? AND version=? AND key=?",
                            (dump(r), eid, version, p["key"]),
                        )
            msg = f"已评估 {len(papers)-len(errors)} 篇"
            if errors:
                msg += f"，{len(errors)} 篇失败：{errors[0]}"
            return dict(ok=True, message=msg)
        with self.library_lock:
            if action == "zotero" and any(not p.get("doi") for p in papers):
                raise ValueError(
                    "所选论文缺少 DOI，无法可靠查重，请取消勾选无 DOI 的条目"
                )
            added = 0
            for p in papers:
                with self.connection() as db:
                    existing = article_row(db, p)
                if existing:
                    p.update(article_id=existing[0], zotero_key=existing[1])
                else:
                    # 检索分与 AI 分只留在 explore_hits；入库沿用手动添加的默认评分，
                    # 不能把模型分数写成 score_model=manual
                    aid = self.ctx.db.save_manual_article(
                        dict(p, pub_date=str(p.get("year") or ""))
                    )
                    if not aid:
                        raise ValueError(f"已新增 {added} 篇，部分记录冲突，请刷新核对")
                    p.update(article_id=aid, zotero_key=None)
                    added += 1
            msg = f"新增入库 {added} 篇，已有 {len(papers)-added} 篇"
            if action == "zotero":
                from integrations.explore_zotero import CollectionError, push_detailed

                try:
                    result = push_detailed(config, data, papers, self.ctx.db, check_sync=True)
                except CollectionError as exc:
                    raise ValueError(msg + "。" + str(exc)) from None
                except Exception as exc:
                    log.warning("探索导出失败 (%s)", type(exc).__name__)
                    raise ValueError(
                        msg + "。Zotero 导入未完成，请检查连接、写入权限和分类后重试"
                    ) from None
                return dict(
                    ok=True,
                    message=msg + "。" + result["report"],
                    cloud_saved=True,
                    zotero_sync=result["sync"],
                    zotero_target=result["target"],
                )
            return dict(ok=True, message=msg)
