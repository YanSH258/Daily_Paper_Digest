/* library.js - 文献库视图：全部/收藏 tab、筛选、星标、标签、分页 */
"use strict";

const Library = {
  page: 0,
  perPage: 50,
  total: 0,
  tab: "all",
  loadedOnce: false,
  selection: new Set(),

  _toast(message, kind = "info") {
    if (typeof UI !== "undefined") this._toast(message, kind);
    else if (kind === "error") alert(message);
  },

  _confirm(options, fallback) {
    if (typeof UI !== "undefined") return UI.confirm(options);
    return Promise.resolve(confirm(fallback || options.message || "确定？"));
  },

  _prompt(options) {
    if (typeof UI !== "undefined") return UI.prompt(options);
    return Promise.resolve(prompt(options.title || "输入内容", options.value || ""));
  },

  init() {
    const tabs = document.getElementById("libraryTabs");
    tabs.addEventListener("click", (e) => {
      const btn = e.target.closest(".tab");
      if (!btn) return;
      this.tab = btn.dataset.tab;
      tabs.querySelectorAll(".tab").forEach((t) => {
        const on = t === btn;
        t.classList.toggle("active", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
      });
      this.page = 0;
      this.load();
    });
    // 回车即查询
    document.getElementById("q").addEventListener("keydown", (e) => {
      if (e.key === "Enter") this.search();
    });
    // 点“更多操作”里的任一项后收起菜单
    const more = document.getElementById("libraryMore");
    if (more) {
      more.querySelectorAll("button").forEach((b) => {
        b.addEventListener("click", () => { more.open = false; });
      });
    }
  },

  search() {
    this.page = 0;
    this.load();
  },

  toggleManualAdd() {
    const panel = document.getElementById("manualAddPanel");
    if (!panel) return;
    const show = panel.style.display === "none" || !panel.style.display;
    panel.style.display = show ? "block" : "none";
    if (show) document.getElementById("maDoi")?.focus();
  },

  async fetchByDoi() {
    const msg = document.getElementById("manualAddMsg");
    const doi = (document.getElementById("maDoi").value || "").trim();
    if (!doi) {
      msg.innerHTML = '<span class="err">请先填 DOI</span>';
      return;
    }
    msg.textContent = "正在从 OpenAlex 补全…";
    try {
      const res = await API.post("/api/articles/manual", { doi, dry_run: true });
      if (!res.ok) throw new Error(res.error || "补全失败");
      const a = res.article || {};
      const set = (id, v) => {
        const el = document.getElementById(id);
        if (el && v) el.value = v;
      };
      set("maTitle", a.title);
      set("maJournal", a.journal);
      set("maDate", a.pub_date);
      set("maAuthors", a.authors);
      set("maUrl", a.url);
      const abs = document.getElementById("maAbstract");
      if (abs && a.abstract) abs.value = a.abstract;
      const src = res.fetched_from === "crossref" ? "Crossref"
        : (res.fetched_from === "openalex+crossref" ? "OpenAlex 与 Crossref"
        : (res.fetched_from === "arxiv" ? "arXiv" : "OpenAlex"));
      msg.innerHTML = res.fetched_from
        ? `<span class="ok">已从 ${src} 补全，请核对后点「加入文献库」</span>`
        : '<span class="err">没查到这篇的元数据（DOI 已查 OpenAlex/Crossref，arXiv 编号已查 arXiv），请手动填写后加入</span>';
    } catch (e) {
      msg.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },

  async submitManualAdd() {
    const msg = document.getElementById("manualAddMsg");
    const val = (id) => (document.getElementById(id)?.value || "").trim();
    const body = {
      doi: val("maDoi"),
      title: val("maTitle"),
      journal: val("maJournal"),
      pub_date: val("maDate"),
      authors: val("maAuthors"),
      url: val("maUrl"),
      tags: val("maTags"),
      topic: val("maTopic"),
      abstract: document.getElementById("maAbstract")?.value || "",
    };
    if (!body.doi && !body.title) {
      msg.innerHTML = '<span class="err">至少填 DOI 或标题</span>';
      return;
    }
    msg.textContent = "添加中…";
    try {
      const res = await API.post("/api/articles/manual", body);
      if (res.duplicate) {
        msg.innerHTML = `<span class="err">库中已有该文献（id=${res.id}）</span>`;
        return;
      }
      if (!res.ok) throw new Error(res.error || "添加失败");
      msg.innerHTML = `<span class="ok">✓ 已添加 id=${res.id} · <a href="/article/${res.id}" target="_blank">打开</a></span>`;
      this._clearManualForm();
      this.page = 0;
      this.load();
    } catch (e) {
      msg.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },

  _clearManualForm() {
    ["maDoi", "maTitle", "maJournal", "maDate", "maAuthors", "maUrl", "maTags", "maAbstract"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.value = "";
    });
    const topic = document.getElementById("maTopic");
    if (topic) topic.value = "";
  },

  onScorePreset(val) {
    const input = document.getElementById("minScore");
    if (val === "custom") {
      input.hidden = false;
      input.focus();
    } else {
      input.hidden = true;
      input.value = val || "0";
    }
    this.page = 0;
    this.load();
  },

  currentMinScore() {
    return document.getElementById("minScore").value || "0";
  },

  async cleanupLow() {
    // 一键自包含：直接给出三档阈值与数量，点哪档删哪档（不依赖筛选与浏览器弹窗）
    const bar = document.getElementById("cleanupConfirm");
    const msg = document.getElementById("cleanupMsg");
    if (!bar || !msg) return;
    bar.hidden = false;
    msg.textContent = "统计中...";
    const tiers = [3, 5, 7];
    const counts = {};
    for (const t of tiers) {
      try {
        const p = await API.post("/api/articles/cleanup", { min_score: t, preview: true });
        counts[t] = p.would_delete || 0;
      } catch (e) {
        msg.innerHTML = `<span class="err">统计失败: ${API.esc(e.message)}</span>`;
        return;
      }
    }
    msg.innerHTML = "选择阈值（收藏 / 笔记 / 标签 / Zotero / 阅读状态会被保留）：" +
      tiers.map((t) => `<button class="secondary small-btn" onclick="Library.cleanupExecute(${t})">≥${t}：删除 ${counts[t]} 篇</button>`).join(" ");
  },

  async cleanupExecute(t) {
    const ok = await this._confirm({
      title: `删除评分低于 ${t} 的文献？`,
      message: "只删除没有收藏、笔记、标签、Zotero 关联和阅读状态的文献。\n此操作不可恢复。",
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    const msg = document.getElementById("cleanupMsg");
    const btns = msg ? msg.parentElement.querySelectorAll("button") : [];
    btns.forEach((b) => { if (b.className.includes("small-btn")) b.disabled = true; });
    try {
      const resp = await API.post("/api/articles/cleanup", { min_score: t, preview: false });
      if (resp.ok) {
        msg.innerHTML = `<span class="ok">已删除 ${resp.deleted} 篇</span>`;
        this.load();
      } else {
        msg.innerHTML = `<span class="err">删除失败: ${API.esc(resp.error || "未知")}</span>`;
      }
    } catch (e) {
      msg.innerHTML = `<span class="err">删除失败: ${API.esc(e.message)}</span>`;
    }
  },


  cleanupCancel() {
    const bar = document.getElementById("cleanupConfirm");
    if (bar) bar.hidden = true;
  },

  async translateTitles() {
    const btn = document.getElementById("translateBtn");
    const items = this.lastItems || [];
    if (!items.length) return this._toast("当前页没有文献，请先加载文献库", "error");
    const ok = await this._confirm({
      title: `翻译当前页 ${items.length} 条标题？`,
      message: "提交为后台任务，可在「运行任务」查看进度和重试。",
      confirmText: "提交翻译",
    });
    if (!ok) return;
    if (btn) { btn.disabled = true; btn.textContent = "提交中…"; }
    try {
      await BatchTasks.submit("translate", items.map(a => a.id));
      this._toast("已提交标题翻译任务", "success");
    } catch (e) {
      this._toast("后台翻译提交失败：" + e.message, "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "翻译当前页标题"; }
    }
  },

  journalMeta(a) {
    const parts = [];
    parts.push(API.esc(a.journal || "未知期刊"));
    if (a.impact_factor != null && a.impact_factor !== "") {
      parts.push(`IF ${Number(a.impact_factor).toFixed(1)}`);
    }
    const zone = API.casZoneLabel(a.cas_zone);
    if (zone) parts.push(`中科院 ${API.esc(zone)}`);
    return parts;
  },

  refresh() {
    if (document.getElementById("view-database").hidden) return;
    this.load();
  },

  async loadTags() {
    const sel = document.getElementById("tagFilter");
    const current = sel.value;
    try {
      const data = await API.get("/api/tags");
      sel.innerHTML = '<option value="">全部标签</option>';
      for (const t of data.items || []) {
        const opt = document.createElement("option");
        opt.value = t.tag;
        opt.textContent = `${t.tag} (${t.count})`;
        sel.appendChild(opt);
      }
      if ([...sel.options].some((o) => o.value === current)) sel.value = current;
    } catch (e) { /* 标签下拉加载失败不阻塞列表 */ }
  },

  viewMode: (() => {
    try { return localStorage.getItem("dsh_view_mode") || "card"; } catch (e) { return "card"; }
  })(),

  setViewMode(mode) {
    this.viewMode = mode;
    try { localStorage.setItem("dsh_view_mode", mode); } catch (e) { /* 本地存储不可用 */ }
    const cardBtn = document.getElementById("viewModeCard");
    const tableBtn = document.getElementById("viewModeTable");
    const cardWrap = document.getElementById("articleCardContainer");
    const tableWrap = document.getElementById("articleTableWrap");

    if (cardBtn) {
      cardBtn.classList.toggle("active", mode === "card");
      cardBtn.setAttribute("aria-pressed", mode === "card" ? "true" : "false");
    }
    if (tableBtn) {
      tableBtn.classList.toggle("active", mode === "table");
      tableBtn.setAttribute("aria-pressed", mode === "table" ? "true" : "false");
    }
    if (cardWrap) {
      if (mode === "card") { cardWrap.removeAttribute("hidden"); cardWrap.style.display = "grid"; }
      else { cardWrap.setAttribute("hidden", ""); cardWrap.style.display = "none"; }
    }
    if (tableWrap) {
      if (mode === "table") { tableWrap.removeAttribute("hidden"); tableWrap.style.display = "block"; }
      else { tableWrap.setAttribute("hidden", ""); tableWrap.style.display = "none"; }
    }
  },

  async load() {
    this.loadedOnce = true;
    this.setViewMode(this.viewMode);
    const q = document.getElementById("q").value.trim();
    const journal = document.getElementById("journal").value;
    const topic = document.getElementById("topic").value;
    const tag = document.getElementById("tagFilter").value;
    const readStatus = document.getElementById("readStatusFilter").value;
    const minScore = document.getElementById("minScore").value || "0";
    const analyzedOnly = document.getElementById("analyzedOnly").checked ? "true" : "false";
    const params = new URLSearchParams({
      q, journal, topic, tag, min_score: minScore, analyzed_only: analyzedOnly,
      read_status: readStatus,
      starred: this.tab === "starred" ? "true" : "false",
      limit: String(this.perPage),
      offset: String(this.page * this.perPage),
    });

    const summaryEl = document.getElementById("summary");
    summaryEl.textContent = "查询中…";
    this.renderLoading();
    const seq = (this._seq = (this._seq || 0) + 1);
    try {
      try { history.replaceState(null, "", "#" + params.toString()); } catch (e) {}
      const data = await API.get("/api/articles?" + params.toString());
      if (seq !== this._seq) return;
      this.total = data.total ?? data.items.length;
      this.lastItems = data.items || [];
      this.renderCards(data.items);
      this.renderRows(data.items);
      this.renderJournals(data.journals);
      this.renderTopics(data.topic_names);
      this.renderPagination();
      summaryEl.textContent = `共 ${this.total} 篇` +
        (this.total > this.perPage ? ` · 第 ${this.page + 1}/${Math.ceil(this.total / this.perPage)} 页` : "");
    } catch (e) {
      if (seq !== this._seq) return;
      summaryEl.textContent = "查询失败";
      this.renderError(e);
    }
  },

  renderLoading() {
    const icon = (name) => (API.icon ? API.icon(name) : "");
    const card = document.getElementById("articleCardContainer");
    if (card) {
      card.innerHTML = Array.from({ length: 6 }).map(() => `
        <div class="article-feed-card" style="gap:10px;">
          <div class="skeleton" style="height:18px;width:45%"></div>
          <div class="skeleton" style="height:14px"></div>
          <div class="skeleton" style="height:14px;width:75%"></div>
          <div class="skeleton" style="height:40px"></div>
          <div class="skeleton" style="height:14px;width:55%"></div>
        </div>`).join("");
    }
    const tbody = document.querySelector("#articleTable tbody");
    if (tbody) tbody.innerHTML = `<tr><td colspan="10" class="small muted">${icon("search")} 加载中…</td></tr>`;
    const pager = document.getElementById("pagination");
    if (pager) pager.innerHTML = "";
    this.lastItems = [];
    this.renderBatchBar();
  },

  renderError(error) {
    const icon = (name) => (API.icon ? API.icon(name) : "");
    const card = document.getElementById("articleCardContainer");
    if (card) {
      card.innerHTML = `
        <div class="error-state" style="grid-column:1/-1;">
          ${icon("alert")}
          <strong>文献库查询失败</strong>
          <span>${API.esc(error.message)}</span>
          <button class="secondary small-btn" onclick="Library.load()">重试</button>
        </div>`;
    }
    const tbody = document.querySelector("#articleTable tbody");
    if (tbody) tbody.innerHTML = `<tr><td colspan="10" class="err">查询失败：${API.esc(error.message)}</td></tr>`;
    const pager = document.getElementById("pagination");
    if (pager) pager.innerHTML = "";
  },

  resetFilters() {
    for (const id of ["q", "journal", "topic", "tagFilter", "readStatusFilter"]) {
      const el = document.getElementById(id);
      if (el) el.value = "";
    }
    const min = document.getElementById("minScore");
    if (min) { min.value = "0"; min.hidden = true; }
    const preset = document.getElementById("scorePreset");
    if (preset) preset.value = "0";
    const analyzed = document.getElementById("analyzedOnly");
    if (analyzed) analyzed.checked = false;
    this.tab = "all";
    document.querySelectorAll("#libraryTabs .tab").forEach((t) => {
      const on = t.dataset.tab === "all";
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    this.page = 0;
    this.load();
  },

  evidenceBadge(a) {
    if (a.evidence_level === "FULLTEXT") return '<span class="ev-badge ev-full">全文依据</span>';
    if (a.evidence_level === "ABSTRACT_ONLY") return '<span class="ev-badge ev-abstract">摘要依据</span>';
    return '<span class="ev-badge ev-unknown">依据未知</span>';
  },

  statusChip(a) {
    const map = { queued: ["待读", "st-queued"], reading: ["在读", "st-reading"], read: ["已读", "st-read"] };
    const s = map[a.read_status];
    return s ? `<span class="status-chip ${s[1]}">${s[0]}</span>` : "";
  },

  renderCards(items) {
    const container = document.getElementById("articleCardContainer");
    if (!container) return;
    container.innerHTML = "";
    const icon = (name, cls = "") => (API.icon ? API.icon(name, cls) : "");
    if (!items.length) {
      container.innerHTML = `
        <div class="empty-state">
          ${icon("search")}
          <strong>没有符合条件的文献</strong>
          <span>换个关键词，或清空筛选后再看。</span>
          <button class="secondary small-btn" onclick="Library.resetFilters()">清空筛选</button>
        </div>`;
      this.renderBatchBar();
      return;
    }
    for (const a of items) {
      const tags = (a.tags || "").split(",").map((t) => t.trim()).filter(Boolean);
      const tagBadges = tags.map((t) => `<span class="tag-badge">${API.esc(t)}</span>`).join("");
      const score = Number(a.relevance || 0);
      const scoreClass = API.scoreClass ? API.scoreClass(score) : (score >= 8 ? "high" : score >= 6 ? "mid" : "low");
      const hasAnalysis = Boolean(a.has_analysis || a.analysis);
      const analysisChip = hasAnalysis
        ? (a.evidence_level === "FULLTEXT"
            ? '<span class="badge green">全文解读</span>'
            : a.evidence_level === "ABSTRACT_ONLY"
              ? '<span class="badge blue">摘要解读</span>'
              : '<span class="badge blue">AI 解读</span>')
        : (a.evidence_level === "FULLTEXT" ? '<span class="badge green">全文依据</span>' : "");
      const journalHtml = this.journalMeta(a).map((p, i) =>
        i === 0 ? `<span class="journal-tag">${p}</span>` : `<span class="jmetric">${p}</span>`
      ).join(" ");
      const url = API.safeUrl ? API.safeUrl(a.url) : "";

      const card = document.createElement("div");
      card.className = "article-feed-card";
      card.innerHTML = `
        <div class="feed-card-head">
          <span class="feed-card-score ${scoreClass}" title="相关性评分 0–10">${score.toFixed(1)}</span>
          <div class="feed-card-meta">
            ${journalHtml}
            <span class="topic-tag">${API.esc(a.topic || "未分类")}</span>
            <span class="date-tag">${API.esc(a.pub_date || "")}</span>
          </div>
          <button class="star-btn ${a.starred ? "on" : ""}" data-star="${a.id}" data-val="${a.starred ? 1 : 0}"
            aria-pressed="${a.starred ? "true" : "false"}" aria-label="${a.starred ? "取消收藏" : "收藏"}"
            title="${a.starred ? "取消收藏" : "收藏"}">${icon("star")}</button>
        </div>
        <div class="feed-card-title title-link" data-id="${a.id}" role="link" tabindex="0">
          ${a.title_zh
            ? `<div class="title-zh">${API.esc(API.cleanTitle(a.title_zh))}</div><div class="title-en">${API.esc(API.cleanTitle(a.title || ""))}</div>`
            : `<div class="title-zh">${API.esc(API.cleanTitle(a.title || ""))}</div>`}
        </div>
        ${a.relevance_reason ? `<div class="today-reason"><b>推荐理由</b>　${API.esc(a.relevance_reason)}</div>` : ""}
        <div class="feed-card-authors">${API.esc(a.authors || "作者未提供")}</div>
        <div class="feed-card-foot">
          <div class="feed-card-tags">${tagBadges}</div>
          <div class="feed-card-actions">
            ${this.statusChip(a)}
            ${analysisChip}
            <a class="ext-link" href="/article/${a.id}" target="_blank">阅读页</a>
            ${url ? `<a class="ext-link" href="${API.esc(url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${icon("external", "icon-sm")}原文</a>` : ""}
          </div>
        </div>
      `;
      container.appendChild(card);
    }
    container.querySelectorAll(".title-link[data-id]").forEach((el) => {
      el.addEventListener("click", () => Detail.open(el.dataset.id));
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          Detail.open(el.dataset.id);
        }
      });
    });
    container.querySelectorAll("button[data-star]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this.toggleStar(el);
      });
    });
    this.renderBatchBar();
  },

  renderRows(items) {
    const tbody = document.querySelector("#articleTable tbody");
    tbody.innerHTML = "";
    const icon = (name, cls = "") => (API.icon ? API.icon(name, cls) : "");
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="10" class="small muted">没有符合条件的文献。</td></tr>';
      return;
    }
    for (const a of items) {
      const tr = document.createElement("tr");
      const tags = (a.tags || "").split(",").map((t) => t.trim()).filter(Boolean);
      const tagBadges = tags.length
        ? tags.map((t) => `<span class="tag-badge">${API.esc(t)}</span>`).join("")
        : '<span class="muted small">—</span>';
      const score = Number(a.relevance || 0);
      const scoreClass = API.scoreClass ? API.scoreClass(score) : (score >= 8 ? "high" : score >= 6 ? "mid" : "low");
      const statusMap = { queued: "待读", reading: "在读", read: "已读" };
      const titleText = API.cleanTitle(a.title || "");
      tr.innerHTML = `
        <td><input type="checkbox" data-check="${a.id}" ${this.selection.has(a.id) ? "checked" : ""} aria-label="选择 ${API.esc(titleText)}" /></td>
        <td><button class="star-btn ${a.starred ? "on" : ""}" data-star="${a.id}" data-val="${a.starred ? 1 : 0}"
          aria-pressed="${a.starred ? "true" : "false"}" aria-label="${a.starred ? "取消收藏" : "收藏"}"
          title="${a.starred ? "取消收藏" : "收藏"}">${icon("star")}</button></td>
        <td><span class="feed-card-score ${scoreClass}" title="相关性评分 0–10">${score.toFixed(1)}</span></td>
        <td class="cell-topic"><span class="cell-ellipsis" title="${API.esc(a.topic || "—")}">${API.esc(a.topic || "—")}</span></td>
        <td class="cell-journal"><span class="cell-ellipsis" title="${API.esc(a.journal || "—")}">${API.esc(a.journal || "—")}</span>${a.impact_factor != null && a.impact_factor !== ""
          ? `<div class="small muted">IF ${Number(a.impact_factor).toFixed(1)}${API.casZoneLabel(a.cas_zone) ? " · 中科院 " + API.esc(API.casZoneLabel(a.cas_zone)) : ""}</div>`
          : ""}</td>
        <td class="title-cell"><span class="title-link" data-id="${a.id}" role="link" tabindex="0">${
          a.title_zh ? `<div class="title-zh">${API.esc(API.cleanTitle(a.title_zh))}</div>` : ""
        }<div class="${a.title_zh ? "title-en" : "title-zh"}">${API.esc(titleText)}</div></span></td>
        <td>${tagBadges}</td>
        <td class="nowrap">${statusMap[a.read_status] || '<span class="muted">—</span>'}</td>
        <td class="nowrap mono">${API.esc(a.pub_date || "—")}</td>
        <td>${a.has_analysis
          ? '<span class="dot green" role="img" aria-label="有 AI 解读" title="有 AI 解读"></span>'
          : '<span class="dot muted" role="img" aria-label="暂无 AI 解读" title="暂无 AI 解读"></span>'}</td>
      `;
      tbody.appendChild(tr);
    }
    tbody.querySelectorAll(".title-link[data-id]").forEach((el) => {
      el.addEventListener("click", () => Detail.open(el.dataset.id));
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          Detail.open(el.dataset.id);
        }
      });
    });
    tbody.querySelectorAll("button[data-star]").forEach((el) => {
      el.addEventListener("click", () => this.toggleStar(el));
    });
    tbody.querySelectorAll("input[data-check]").forEach((el) => {
      el.addEventListener("change", () => {
        const id = Number(el.dataset.check);
        if (el.checked) this.selection.add(id); else this.selection.delete(id);
        this.renderBatchBar();
      });
    });
  },

  toggleCheckAll(el) {
    const boxes = document.querySelectorAll("#articleTable tbody input[data-check]");
    boxes.forEach((b) => {
      b.checked = el.checked;
      const id = Number(b.dataset.check);
      if (el.checked) this.selection.add(id); else this.selection.delete(id);
    });
    this.renderBatchBar();
  },

  clearSelection() {
    this.selection.clear();
    this.load();
  },

  renderBatchBar() {
    const bar = document.getElementById("batchBar");
    if (!bar) return;
    bar.hidden = this.selection.size === 0;
    const countEl = document.getElementById("batchCount");
    if (countEl) countEl.textContent = `已选 ${this.selection.size} 篇`;
  },

  async batchSetStatus(status) {
    if (!this.selection.size) return;
    try {
      const resp = await API.post("/api/articles/batch", { ids: [...this.selection], read_status: status });
      if (resp.ok) {
        this.selection.clear();
        this.load();
        this._toast("已更新阅读状态", "success");
      } else {
        this._toast(resp.error || "批量更新失败", "error");
      }
    } catch (e) { this._toast("批量更新失败：" + e.message, "error"); }
  },

  async batchDelete() {
    if (!this.selection.size) return;
    const n = this.selection.size;
    const ok = await this._confirm({
      title: `永久删除选中的 ${n} 篇文献？`,
      message: "会一并删除聊天记录、划线、专题关联等。此操作不可恢复。",
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    try {
      const resp = await API.post("/api/articles/batch-delete", {
        ids: [...this.selection],
        confirm: true,
      });
      if (!resp.ok) throw new Error(resp.error || "删除失败");
      this._toast(`已删除 ${resp.deleted} 篇`, "success");
      this.selection.clear();
      this.page = 0;
      this.load();
    } catch (e) {
      this._toast("删除失败：" + e.message, "error");
    }
  },

  async batchPushZotero() {
    if (!this.selection.size || this.zoteroBusy) return;
    const ok = await this._confirm({
      title: `推送选中的 ${this.selection.size} 篇到 Zotero？`,
      message: "提交为后台任务，可在「运行任务」查看进度和重试。",
      confirmText: "推送",
    });
    if (!ok) return;
    this.zoteroBusy = true;
    try {
      await BatchTasks.submit("zotero", [...this.selection]);
      this._toast("已提交 Zotero 推送任务", "success");
    } catch (e) {
      this._toast("Zotero 后台任务提交失败：" + e.message, "error");
    } finally {
      this.zoteroBusy = false;
    }
  },

  async batchAddToTopic() {
    const tid = document.getElementById("batchTopicSelect").value;
    if (!tid) return this._toast("请先在批量栏选择专题", "error");
    if (!this.selection.size) return;
    try {
      const resp = await API.post(`/api/topics/${tid}/papers`, { ids: [...this.selection] });
      if (resp.ok) {
        this._toast(`已加入专题（新增 ${resp.added} 篇）`, "success");
        this.load();
      } else {
        this._toast(resp.error || "加入失败", "error");
      }
    } catch (e) {
      this._toast("加入失败：" + e.message, "error");
    }
  },

  async runCompare() {
    if (this.selection.size < 2 || this.selection.size > 4) {
      return this._toast("AI 对比需要选择 2–4 篇文献", "error");
    }
    const ok = await this._confirm({
      title: `对比选中的 ${this.selection.size} 篇文献？`,
      message: "将调用 LLM 生成对比，通常需要 30–60 秒。",
      confirmText: "开始对比",
    });
    if (!ok) return;
    try {
      const resp = await API.post("/api/compare", { ids: [...this.selection] });
      if (resp.ok) window.open("/results/" + resp.id, "_blank");
      else this._toast(resp.error || "生成失败", "error");
    } catch (e) {
      this._toast("生成失败：" + e.message, "error");
    }
  },

  async runRelatedWork() {
    if (this.selection.size < 2) return this._toast("草稿段落需要至少选择 2 篇文献", "error");
    const focus = await this._prompt({
      title: "生成 Related Work 草稿",
      message: "可填写写作侧重；留空则按所选文献自动组织。将调用 LLM，约 30–60 秒。",
      placeholder: "例如：强调 MLIP 的跨体系泛化",
      confirmText: "生成草稿",
    });
    if (focus === null) return;
    try {
      const resp = await API.post("/api/related-work", { ids: [...this.selection], focus });
      if (resp.ok) window.open("/results/" + resp.id, "_blank");
      else this._toast(resp.error || "生成失败", "error");
    } catch (e) {
      this._toast("生成失败：" + e.message, "error");
    }
  },

  async batchExportCitation(fmt) {
    if (!this.selection.size) return;
    try {
      const res = await fetch("/api/articles/citation", {
        method: "POST",
        headers: API.headers(),
        body: JSON.stringify({ ids: [...this.selection], format: fmt }),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const text = await res.text();
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `selection.${fmt}`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      this._toast("导出失败：" + e.message, "error");
    }
  },

  renderJournals(journals) {
    if (!journals) return;
    const sel = document.getElementById("journal");
    const current = sel.value;
    sel.innerHTML = '<option value="">全部期刊</option>';
    for (const j of journals) {
      const opt = document.createElement("option");
      opt.value = j;
      opt.textContent = j;
      if (j === current) opt.selected = true;
      sel.appendChild(opt);
    }
  },

  /** 方向筛选/手动添加下拉按服务端当前生效的子方向表刷新（保留首项与已选值） */
  renderTopics(names) {
    if (!names || !names.length) return;  // 服务端未提供时保留页面内置选项
    for (const id of ["topic", "maTopic", "readingTopic"]) {
      const sel = document.getElementById(id);
      if (!sel) continue;
      const first = sel.options[0];  // “全部方向” / “方向（可选）”
      const current = sel.value;
      sel.innerHTML = "";
      if (first) sel.appendChild(first);
      for (const n of names) {
        const opt = document.createElement("option");
        opt.value = n;
        opt.textContent = n;
        if (n === current) opt.selected = true;
        sel.appendChild(opt);
      }
      if ([...sel.options].some((o) => o.value === current)) sel.value = current;
    }
  },

  renderPagination() {
    const el = document.getElementById("pagination");
    const pages = Math.max(1, Math.ceil(this.total / this.perPage));
    el.innerHTML = "";
    if (pages <= 1) return;

    const prev = document.createElement("button");
    prev.className = "secondary";
    prev.textContent = "← 上一页";
    prev.disabled = this.page === 0;
    prev.onclick = () => { this.page--; this.load(); };

    const info = document.createElement("span");
    info.className = "small";
    info.textContent = `第 ${this.page + 1} / ${pages} 页 · 共 ${this.total} 篇`;

    const next = document.createElement("button");
    next.className = "secondary";
    next.textContent = "下一页 →";
    next.disabled = this.page >= pages - 1;
    next.onclick = () => { this.page++; this.load(); };

    el.appendChild(prev);
    el.appendChild(info);
    el.appendChild(next);
  },

  async toggleStar(el) {
    const id = el.dataset.star;
    const newVal = el.dataset.val !== "1";
    try {
      const resp = await API.post(`/api/articles/${id}/star`, { starred: newVal });
      if (!resp.ok) throw new Error(resp.error || "失败");
      el.dataset.val = newVal ? "1" : "0";
      el.classList.toggle("on", newVal);
      if (API.icon) el.innerHTML = API.icon("star");
      el.setAttribute("aria-pressed", newVal ? "true" : "false");
      el.setAttribute("aria-label", newVal ? "取消收藏" : "收藏");
      el.setAttribute("title", newVal ? "取消收藏" : "收藏");
      // 收藏 tab 下取消收藏应移除该行
      if (this.tab === "starred" && !newVal) this.load();
    } catch (e) {
      this._toast("操作失败：" + e.message, "error");
    }
  },
};
