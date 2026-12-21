"""
zotero_client.py - Zotero Web API 封装（基于 pyzotero）

职责：
- 把库内文章推送为 Zotero 条目（journalArticle），幂等（按 DOI 查重）
- 可附带 child note（阅读笔记 / AI 解读速记）与 OA PDF 附件
- PDF 附件策略：本地不存 PDF，附件只出现在 Zotero 端

凭据：
- api_key：环境变量 ZOTERO_API_KEY 或 config.zotero.api_key
- user_id：环境变量 ZOTERO_USER_ID 或 config.zotero.user_id；
  缺省时自动通过 GET https://api.zotero.org/keys/{key} 解析
"""
import hashlib
import html
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

ZOTERO_API_BASE = "https://api.zotero.org"
ZOTERO_LOCAL_API_BASE = "http://127.0.0.1:23119"
ZOTERO_KEY_RE = re.compile(r"^[A-Z0-9]{8}$")
_USER_ID_CACHE: dict[str, tuple[int, str]] = {}


class ZoteroError(RuntimeError):
    """Zotero 操作失败"""


class ZoteroLocalUnavailable(ZoteroError):
    """Zotero 桌面端本地 API 不可用或账号不匹配"""

    def __init__(self, message: str, reason: str = "unreachable") -> None:
        super().__init__(message)
        self.reason = reason


def resolve_user_id(api_key: str) -> tuple[int, str]:
    """通过 API key 反查 user_id 与用户名（Zotero 官方支持）。"""
    import requests
    resp = requests.get(f"{ZOTERO_API_BASE}/keys/{api_key}", timeout=15)
    resp.raise_for_status()
    info = resp.json()
    user_id = info.get("userID")
    if not user_id:
        raise ZoteroError(f"API key 无效或缺少 userID: {info}")
    return int(user_id), info.get("username", "")


def resolve_user_id_from_config(config: dict) -> str:
    """解析当前配置对应的 Zotero user_id，必要时通过 API key 缓存反查。"""
    cfg = (config or {}).get("zotero") or {}
    user_id = (os.environ.get("ZOTERO_USER_ID") or str(cfg.get("user_id") or "")).strip()
    if user_id:
        return user_id
    api_key = (os.environ.get("ZOTERO_API_KEY") or str(cfg.get("api_key") or "")).strip()
    if not api_key:
        raise ZoteroError("Zotero 未配置 api_key（环境变量 ZOTERO_API_KEY 或 config.zotero.api_key）")
    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    cached = _USER_ID_CACHE.get(digest)
    if cached is None:
        cached = resolve_user_id(api_key)
        _USER_ID_CACHE[digest] = cached
    return str(cached[0])


def _normalize_local_base(base_url: str) -> str:
    raw = str(base_url or ZOTERO_LOCAL_API_BASE).strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Zotero 本地 API 地址仅允许本机回环 HTTP 地址")
    return raw


class ZoteroLocalClient:
    """Zotero 桌面端本地只读 API 客户端（显式绕过代理，仅访问回环地址）。"""

    def __init__(self, base_url: str = ZOTERO_LOCAL_API_BASE, timeout: float = 2.0) -> None:
        self.base_url = _normalize_local_base(base_url)
        self.timeout = max(0.2, float(timeout))

    def _get(self, path: str, params: Optional[dict[str, str]] = None):
        import requests
        url = f"{self.base_url}{path}"
        with requests.Session() as sess:
            sess.trust_env = False
            try:
                return sess.get(
                    url,
                    params=params,
                    headers={"Zotero-API-Version": "3"},
                    timeout=self.timeout,
                )
            except requests.RequestException:
                raise ZoteroLocalUnavailable(
                    "无法连接本机 Zotero 桌面端（127.0.0.1:23119），请确认 Zotero 已启动并开启本地 API 通信。",
                    reason="unreachable",
                ) from None

    @staticmethod
    def _check_error_status(resp: Any) -> None:
        code = getattr(resp, "status_code", 0)
        if code == 403:
            raise ZoteroLocalUnavailable(
                "Zotero 桌面端拒绝了本地访问，请在 Zotero「设置 → 高级」开启允许本机应用通信。",
                reason="disabled",
            )
        if code == 400:
            raise ZoteroLocalUnavailable(
                "Zotero 桌面端登录的账号与当前云端配置不一致，无法核验桌面同步状态。",
                reason="account_mismatch",
            )
        if code != 200:
            raise ZoteroLocalUnavailable(
                f"Zotero 桌面端本地 API 返回异常状态（HTTP {code}）。",
                reason="error",
            )

    @staticmethod
    def _verify_library(entry: Any, user_id: str) -> None:
        if not isinstance(entry, dict):
            return
        library = entry.get("library")
        if not isinstance(library, dict):
            return
        if library.get("type") != "user" or str(library.get("id") or "") != str(user_id):
            raise ZoteroLocalUnavailable(
                "Zotero 桌面端登录的用户库与当前云端配置不一致，无法核验桌面同步状态。",
                reason="account_mismatch",
            )

    def probe_user(self, user_id: str) -> dict[str, Any]:
        """只读检测桌面端本地 API 是否可用且匹配目标用户库。"""
        uid = str(user_id or "").strip()
        if not uid.isdigit():
            raise ValueError("无效的 Zotero user_id")
        resp = self._get(f"/api/users/{uid}/collections", params={"limit": "1"})
        self._check_error_status(resp)
        try:
            rows = resp.json()
        except Exception:
            raise ZoteroLocalUnavailable("Zotero 桌面端返回数据格式异常。", reason="error") from None
        if isinstance(rows, list) and rows:
            self._verify_library(rows[0], uid)
        headers = getattr(resp, "headers", {}) or {}
        return {
            "ok": True,
            "server_id": str(headers.get("Zotero-Server-ID") or ""),
            "version": str(headers.get("Last-Modified-Version") or ""),
        }

    def get_collection(self, user_id: str, collection_key: str) -> Optional[dict[str, Any]]:
        """按用户库和 key 查询桌面端分类，不存在时返回 None。"""
        uid = str(user_id or "").strip()
        key = str(collection_key or "").strip()
        if not uid.isdigit() or not ZOTERO_KEY_RE.fullmatch(key):
            raise ValueError("无效的 Zotero 用户库或分类标识")
        resp = self._get(f"/api/users/{uid}/collections/{key}")
        if getattr(resp, "status_code", 0) == 404:
            return None
        self._check_error_status(resp)
        try:
            obj = resp.json()
        except Exception:
            raise ZoteroLocalUnavailable("Zotero 桌面端返回分类数据异常。", reason="error") from None
        if not isinstance(obj, dict):
            raise ZoteroLocalUnavailable("Zotero 桌面端返回分类数据异常。", reason="error")
        self._verify_library(obj, uid)
        data = obj.get("data") or {}
        raw_parent = data.get("parentCollection")
        parent = raw_parent if isinstance(raw_parent, str) else ""
        return {
            "key": str(data.get("key") or obj.get("key") or ""),
            "name": str(data.get("name") or ""),
            "parent": parent,
        }

    def get_items(self, user_id: str, item_keys: list[str]) -> dict[str, dict[str, Any]]:
        """按用户库和条目 key 批量查询桌面端可见条目及其所属分类。"""
        uid = str(user_id or "").strip()
        if not uid.isdigit():
            raise ValueError("无效的 Zotero user_id")
        keys = [k for k in dict.fromkeys(str(x).strip() for x in item_keys) if ZOTERO_KEY_RE.fullmatch(k)]
        if not keys:
            return {}
        found: dict[str, dict[str, Any]] = {}
        for i in range(0, len(keys), 50):
            chunk = keys[i:i + 50]
            resp = self._get(
                f"/api/users/{uid}/items",
                params={"itemKey": ",".join(chunk), "limit": "100"},
            )
            self._check_error_status(resp)
            try:
                rows = resp.json()
            except Exception:
                raise ZoteroLocalUnavailable("Zotero 桌面端返回条目数据异常。", reason="error") from None
            if not isinstance(rows, list):
                raise ZoteroLocalUnavailable("Zotero 桌面端返回条目数据异常。", reason="error")
            for obj in rows:
                self._verify_library(obj, uid)
                data = obj.get("data") or {}
                k = str(data.get("key") or obj.get("key") or "")
                if k:
                    colls = [str(c) for c in (data.get("collections") or []) if isinstance(c, str)]
                    found[k] = {"key": k, "collections": colls}
        return found


def _parse_creators(article: dict) -> list[dict[str, str]]:
    """把库内 authors 字符串解析为 Zotero creators。

    库内格式不统一（"Last, First" 或 "First Last"，分隔符 , 或 ;），
    采用启发式：优先按 ; 分隔；单名内含逗号视为 "Last, First"。
    """
    raw = article.get("authors") or ""
    if isinstance(raw, list):
        names = [str(x).strip() for x in raw if str(x).strip()]
    else:
        names = [x.strip() for x in re.split(r"[;,]", str(raw)) if x.strip()]
        # "Last, First" 风格按 ", " 被拆开了：两两配对还原
        if len(names) % 2 == 0 and all(" " not in n for n in names):
            names = [f"{names[i]}, {names[i+1]}" for i in range(0, len(names), 2)]
    creators = []
    for name in names[:30]:
        if "," in name:
            last, _, first = name.partition(",")
            creators.append({"creatorType": "author", "lastName": last.strip(),
                             "firstName": first.strip()})
        else:
            parts = name.split()
            if len(parts) > 1:
                creators.append({"creatorType": "author", "lastName": parts[-1],
                                 "firstName": " ".join(parts[:-1])})
            else:
                creators.append({"creatorType": "author", "lastName": name, "firstName": ""})
    return creators


class ZoteroClient:
    def __init__(self, config: dict) -> None:
        cfg = config.get("zotero", {}) or {}
        self.api_key = (os.environ.get("ZOTERO_API_KEY") or str(cfg.get("api_key") or "")).strip()
        self.collection = str(cfg.get("collection") or "").strip()
        self.include_note = bool(cfg.get("include_note", True))
        self.attach_oa_pdf = bool(cfg.get("attach_oa_pdf", True))
        self.unpaywall_email_for_pdf = str((config or {}).get("unpaywall_email") or "your@email.com")
        if not self.api_key:
            raise ZoteroError("Zotero 未配置 api_key（环境变量 ZOTERO_API_KEY 或 config.zotero.api_key）")
        self.user_id = (os.environ.get("ZOTERO_USER_ID") or str(cfg.get("user_id") or "")).strip()
        if not self.user_id:
            uid, username = resolve_user_id(self.api_key)
            self.user_id = str(uid)
            logger.info("Zotero user_id 自动解析: %s (%s)", uid, username)
        from pyzotero.zotero import Zotero
        self.zot = Zotero(self.user_id, "user", self.api_key)
        self._collection_key = self._resolve_collection_key(self.collection)

    def _resolve_collection_key(self, coll: str) -> str:
        """collection 可填 key 或名称；名称自动解析为 key。"""
        if not coll:
            return ""
        # Zotero collection key 形如 8 位大写字母数字
        if re.fullmatch(r"[A-Z0-9]{8}", coll):
            return coll
        try:
            for c in self.zot.collections():
                data = c.get("data") or {}
                if data.get("name") == coll:
                    logger.info("Zotero collection 名称解析: %s -> %s", coll, data.get("key"))
                    return str(data.get("key") or "")
        except Exception as e:  # noqa: BLE001
            logger.warning("解析 collection 名称失败 (%s): %s", coll, e)
        raise ZoteroError(
            f"Zotero collection 无效: {coll!r}（请填 8 位 collection key，或精确的 collection 名称）"
        )

    # ── 连接测试 ────────────────────────────────────────────────
    def test_connection(self) -> dict[str, Any]:
        try:
            info = self.zot.key_info()
            collections = []
            try:
                collections = [
                    {"key": c["data"]["key"], "name": c["data"]["name"]}
                    for c in self.zot.collections()
                ]
            except Exception as e:  # noqa: BLE001 - collections 拉取失败不阻塞测试
                logger.warning("拉取 Zotero collections 失败: %s", e)
            return {"ok": True, "username": info.get("username", ""),
                    "user_id": self.user_id, "collections": collections}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ── 查重 ────────────────────────────────────────────────────
    def find_item_by_doi(self, doi: str) -> Optional[str]:
        """按 DOI 查已有条目，返回 item key；Zotero 端幂等的关键。

        注意：Zotero 搜索索引对新写入条目有秒级延迟，因此这里只作为
        兜底（首次推送历史旧库时用）；应用层会先查本地 zotero_key 字段。
        """
        if not doi:
            return None
        doi = doi.strip().lower()
        for attempt in range(2):
            try:
                items = self.zot.everything(self.zot.items(q=doi, qmode="everything", limit=100))
            except Exception as e:  # noqa: BLE001
                # 查重失败时继续创建可能导致重复；上层应感知失败
                raise ZoteroError(f"Zotero DOI 查重失败，已中止本次推送: {e}") from e
            for item in items:
                data = item.get("data", {})
                remote = str(data.get("DOI") or data.get("doi") or "").strip().lower()
                if re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", remote) == doi:
                    return data.get("key") or item.get("key")
            if attempt == 0:
                import time
                time.sleep(1.5)  # 等搜索索引跟上
        return None

    # ── 推送 ────────────────────────────────────────────────────
    def push_article(self, article: dict, collection: Optional[str] = None) -> str:
        """推送单篇文章；已存在（按 DOI）则直接返回已有 key。"""
        return self.sync_article(article, collection=collection)["key"]

    def sync_article(self, article: dict, collection: Optional[str] = None,
                     save_key: Optional[Callable[[str], bool]] = None) -> dict:
        """先保存父条目标识，再按远端子条目补齐笔记/PDF；重试不重建父条目。"""
        key = article.get("zotero_key") or self.find_item_by_doi(article.get("doi") or "")
        already = bool(key)
        if not key:
            key = self._create_article(article, collection)
        result = {"ok": True, "key": key, "already": already,
                  "note": "disabled", "pdf": "disabled", "warnings": []}
        if save_key is not None and not save_key(key):
            return {**result, "ok": False, "error": f"Zotero 条目 {key} 已存在，但本地记录保存失败；请先恢复本地记录，避免重复创建",
                    "retryable": bool(article.get("doi") or article.get("zotero_key"))}
        try:
            children = (self.zot.everything(self.zot.children(key))
                        if already and (self.include_note or self.attach_oa_pdf) else [])
        except Exception:
            result["warnings"].append("无法核验远端附件，请重试补齐")
            result.update(note="unknown", pdf="unknown")
            return result
        data = [child.get("data", {}) for child in children]
        if self.include_note:
            note_text = self._build_note(article)
            if any(d.get("itemType") == "note" and
                   (d.get("note") == note_text or any(t.get("tag") == "daily-paper-digest-note"
                    for t in d.get("tags", []))) for d in data):
                result["note"] = "present"
            else:
                try:
                    note = self.zot.item_template("note")
                    note.update(note=note_text, parentItem=key,
                                tags=[{"tag": "daily-paper-digest-note"}])
                    response = self.zot.create_items([note])
                    if not (response.get("success") or {}).get("0"):
                        raise ZoteroError("笔记创建未成功")
                    result["note"] = "created"
                except Exception:
                    result["note"] = "failed"
                    result["warnings"].append("笔记未完成，请重试补齐")
        if self.attach_oa_pdf:
            pdfs = [d for d in data if d.get("itemType") == "attachment" and
                    d.get("contentType") == "application/pdf" and
                    d.get("linkMode") == "imported_file"]
            if any(d.get("md5") for d in pdfs):
                result["pdf"] = "present"
            else:
                try:
                    oa_url = self._resolve_pdf_url(article)
                    if oa_url:
                        pending = next((d for d in pdfs if d.get("title") == "OA PDF"), None)
                        self._attach_pdf(key, oa_url, pending)
                        result["pdf"] = "uploaded"
                    else:
                        result["pdf"] = "unavailable"
                        result["warnings"].append("尚未找到开放获取 PDF，可稍后重试")
                except Exception:
                    result["pdf"] = "failed"
                    result["warnings"].append("PDF 未完成，请重试补齐")
        return result

    def _create_article(self, article: dict, collection: Optional[str]) -> str:
        return self.create_article_item(article, collection)

    def create_article_item(self, article: dict, collection: Optional[str] = None) -> str:
        """Create the parent only, after caller has checked for an existing item."""
        doi = (article.get("doi") or "").strip().lower()
        template = self.zot.item_template("journalArticle")
        template["title"] = article.get("title") or "Untitled"
        source = article.get("journal") or ""
        template["publicationTitle"] = source
        template["DOI"] = doi
        template["url"] = article.get("url") or ""
        template["abstractNote"] = (article.get("abstract") or "")[:3000]
        pub = str(article.get("pub_date") or "")
        if pub:
            template["date"] = pub
        m = re.match(r"^(\d{4})-", pub)
        if m:
            template["date"] = pub
            # Zotero 的 date 字段可含完整日期；年份单独解析
        template["creators"] = _parse_creators(article)
        template["tags"] = [{"tag": t} for t in self._article_tags(article)]
        coll = collection or self._collection_key
        if coll and not re.fullmatch(r"[A-Z0-9]{8}", str(coll)):
            coll = self._resolve_collection_key(str(coll))
        if coll:
            template["collections"] = [coll]

        resp = self.zot.create_items([template])
        success = (resp.get("success") or {})
        if "0" not in success:
            raise ZoteroError(f"Zotero 创建条目失败: {resp.get('failed') or resp}")
        return success["0"]

    def _article_tags(self, article: dict) -> list[str]:
        tags = []
        if article.get("topic"):
            tags.append(str(article["topic"]))
        for t in str(article.get("tags") or "").split(","):
            t = t.strip()
            if t:
                tags.append(t)
        tags.append("daily-paper-digest")
        return tags[:15]

    @staticmethod
    def _build_note(article: dict) -> str:
        lines = [f"<p><b>推荐理由</b>：{html.escape(str(article.get('relevance_reason') or '—'))}</p>"]
        score = article.get("relevance")
        if score is not None:
            lines.append(f"<p><b>相关性</b>：{float(score):.1f}/10"
                         f"（{html.escape(str(article.get('evidence_level') or 'UNKNOWN'))} 依据）</p>")
        note = (article.get("note") or "").strip()
        if note:
            escaped = (note.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                       .replace("\n", "<br>"))
            lines.append(f"<p><b>我的笔记</b>：<br>{escaped}</p>")
        analysis = (article.get("analysis") or "").strip()
        if analysis:
            lines.append("<p><b>AI 解读速记</b>（详见工作台）：</p>")
            plain = re.sub(r"#+\s*", "", analysis)[:1200]
            plain = plain.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            lines.append(f"<pre>{plain}</pre>")
        return "".join(lines)

    def _resolve_pdf_url(self, article: dict) -> Optional[str]:
        """为条目找一个可下载的 PDF 链接（供 Zotero 附件）。

        优先级：已抓取记录的全文链接 → arXiv（预印本 PDF 恒可用）
        → Unpaywall 查 OA 副本（正式出版物，一次 API 调用）。
        """
        url = article.get("fulltext_url") or ""
        if url.lower().endswith(".pdf") or "pdf" in url.lower():
            return url

        # arXiv：从 URL 或 DOI 构造，PDF 恒可用
        import re as _re
        arxiv = None
        for src in (article.get("url") or "", article.get("doi") or ""):
            m = _re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+)", str(src))
            if m:
                arxiv = m.group(1).rstrip(".")
                break
            m = _re.search(r"10\.48550/arXiv\.(\S+)", str(src), _re.I)
            if m:
                arxiv = m.group(1)
                break
        if arxiv:
            return f"https://arxiv.org/pdf/{arxiv}"

        # 正式出版物：查 Unpaywall 的 OA PDF 副本
        doi = (article.get("doi") or "").strip()
        if doi:
            try:
                from fetchers.oa_fetcher import get_oa_url
                oa = get_oa_url(doi, email=self.unpaywall_email_for_pdf)
                if oa and ".pdf" in oa.lower():
                    return oa
            except Exception as e:  # noqa: BLE001 - 查询失败不阻断推送
                logger.debug("Unpaywall OA 查询失败 (%s): %s", doi, e)
        return None

    def _attach_pdf(self, item_key: str, pdf_url: str, pending: Optional[dict] = None) -> None:
        import requests
        resp = requests.get(pdf_url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        if len(resp.content) < 1000 or not resp.content.startswith(b"%PDF"):
            raise ZoteroError("下载内容不是有效 PDF")
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(resp.content)
            tmp_path = f.name
        try:
            att = dict(pending) if pending else self.zot.item_template("attachment", linkmode="imported_file")
            att.update(parentItem=item_key, linkMode="imported_file", title="OA PDF",
                       contentType="application/pdf", filename=Path(tmp_path).name)
            if not pending:
                created = self.zot.create_items([att])
                att_key = (created.get("success") or {}).get("0")
                if not att_key:
                    raise ZoteroError("创建附件条目失败")
                att["key"] = att_key
            response = self.zot.upload_attachments([att], item_key, basedir=str(Path(tmp_path).parent))
            if response.get("failure") or not (response.get("success") or response.get("unchanged")):
                raise ZoteroError("PDF 上传未成功")
        finally:
            Path(tmp_path).unlink(missing_ok=True)
