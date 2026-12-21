/* reading.js - 阅读清单：待读 / 在读 / 已读，批量状态与导出 */
"use strict";

const Reading = {
  page: 0,
  perPage: 50,
  total: 0,
  status: "queued",
  topic: "",
  selection: new Set(),
  topicsLoaded: false,

  init() {
    const tabs = document.getElementById("readingTabs");
    tabs.addEventListener("click", (e) => {
      const btn = e.target.closest(".tab");
      if (!btn) return;
      this.status = btn.dataset.status;
      this.page = 0;
      this.selection.clear();
      tabs.querySelectorAll(".tab").forEach((t) => {
        const on = t === btn;
        t.classList.toggle("active", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
      });
      this.load();
    });
    document.getElementById("readingTopic").addEventListener("change", () => {
      this.topic = document.getElementById("readingTopic").value;
      this.page = 0;
      this.selection.clear();
      this.load();
    });
    const initial = tabs.querySelector('[data-status="queued"]');
    initial.classList.add("active");
    initial.setAttribute("aria-selected", "true");
    this.loadTopics();
  },

  /** 阅读清单可能先于文献库打开：单独取一次方向列表，避免筛选下拉为空 */
  async loadTopics() {
    if (this._topicsLoaded) return;
    try {
      const data = await API.get("/api/articles?limit=1&min_score=0");
      const names = data.topic_names || [];
      if (!names.length) return;
      this.fillTopics(names);
      this._topicsLoaded = true;
    } catch (e) { /* 方向列表加载失败不阻塞清单 */ }
  },

  fillTopics(names) {
    const sel = document.getElementById("readingTopic");
    if (!sel) return;
    const first = sel.options[0];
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
  },

  refresh() {
    if (document.getElementById("view-reading").hidden) return;
    this.load();
  },

  async load() {
    const summaryEl = document.getElementById("readingSummary");
    summaryEl.textContent = "查询中…";
    this.renderLoading();
    const params = new URLSearchParams({
      read_status: this.status,
      topic: this.topic,
      limit: String(this.perPage),
      offset: String(this.page * this.perPage),
      min_score: "0",
    });
    try {
      const data = await API.get("/api/articles?" + params.toString());
      this.total = data.total ?? data.items.length;
      this.renderList(data.items);
      this.renderPagination();
      summaryEl.textContent = `共 ${this.total} 篇`;
    } catch (e) {
      summaryEl.textContent = "查询失败";
      const el = document.getElementById("readingList");
      el.innerHTML = `
        <div class="error-state">
          ${API.icon ? API.icon("alert") : ""}
          <strong>阅读清单加载失败</strong>
          <span>${API.esc(e.message)}</span>
          <button class="secondary small-btn" onclick="Reading.load()">重试</button>
        </div>`;
      const pager = document.getElementById("readingPagination");
      if (pager) pager.innerHTML = "";
    }
  },

  renderLoading() {
    const el = document.getElementById("readingList");
    if (!el) return;
    el.innerHTML = Array.from({ length: 5 }).map(() =>
      '<div class="reading-row"><div class="skeleton" style="width:100%;height:34px"></div></div>'
    ).join("");
  },

  renderList(items) {
    const el = document.getElementById("readingList");
    el.innerHTML = "";
    if (!items.length) {
      el.innerHTML = `
        <div class="empty-state">
          ${API.icon ? API.icon("bookmark") : ""}
          <strong>这个状态下暂时没有文献</strong>
          <span>在文献库勾选论文并「加入待读」后会出现在这里。</span>
        </div>`;
      this.renderBatchBar();
      return;
    }
    for (const a of items) {
      const score = Number(a.relevance || 0);
      const scoreClass = API.scoreClass ? API.scoreClass(score) : (score >= 8 ? "high" : score >= 6 ? "mid" : "low");
      const checked = this.selection.has(a.id);
      const row = document.createElement("div");
      row.className = "reading-row";
      row.innerHTML = `
        <input type="checkbox" data-check="${a.id}" ${checked ? "checked" : ""} aria-label="选择 ${API.esc(API.cleanTitle(a.title || ""))}" />
        <span class="feed-card-score ${scoreClass}" title="相关性评分 0–10">${score ? score.toFixed(1) : "—"}</span>
        <div class="reading-row-main">
          <a class="reading-row-title" href="/article/${a.id}" target="_blank">${API.esc(API.cleanTitle(a.title || ""))}</a>
          <div class="small muted">
            <span class="journal-tag">${API.esc(a.journal || "")}</span>
            <span class="topic-tag">${API.esc(a.topic || "")}</span>
            ${a.has_analysis ? '<span class="badge blue">AI 解读</span>' : ""}
            ${a.read_status === "read" ? "已读" : a.read_status === "reading" ? "在读" : ""}
          </div>
        </div>
        <div class="reading-row-ops">
          ${this.status !== "reading" ? `<button class="secondary small-btn" onclick="Reading.setStatus(${a.id}, 'reading')">开始读</button>` : ""}
          ${this.status !== "read" ? `<button class="secondary small-btn" onclick="Reading.setStatus(${a.id}, 'read')">已读</button>` : ""}
          <button class="secondary small-btn" onclick="Reading.setStatus(${a.id}, '')">移出</button>
          <button class="link-btn" onclick="Detail.open(${a.id})">详情</button>
        </div>
      `;
      row.querySelector("[data-check]").addEventListener("change", (e) => {
        const id = Number(e.target.dataset.check);
        if (e.target.checked) this.selection.add(id);
        else this.selection.delete(id);
        this.renderBatchBar();
      });
      el.appendChild(row);
    }
    this.renderBatchBar();
  },

  renderBatchBar() {
    const bar = document.getElementById("readingBatchBar");
    const countEl = document.getElementById("readingBatchCount");
    bar.hidden = this.selection.size === 0;
    countEl.textContent = `已选 ${this.selection.size} 篇`;
  },

  clearSelection() {
    this.selection.clear();
    this.load();
  },

  async setStatus(id, status) {
    try {
      await API.post(`/api/articles/${id}/status`, { read_status: status });
      this.selection.delete(id);
      this.load();
    } catch (e) {
      UI.toast("更新失败：" + e.message, "error");
    }
  },

  async batchSetStatus(status) {
    if (!this.selection.size) return;
    try {
      const resp = await API.post("/api/articles/batch", {
        ids: [...this.selection],
        read_status: status,
      });
      if (resp.ok) {
        this.selection.clear();
        this.load();
      } else {
        UI.toast(resp.error || "批量更新失败", "error");
      }
    } catch (e) {
      UI.toast("批量更新失败：" + e.message, "error");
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
      this.download(text, `reading.${fmt}`);
    } catch (e) {
      UI.toast("导出失败：" + e.message, "error");
    }
  },

  download(text, filename) {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    URL.revokeObjectURL(a.href);
  },

  renderPagination() {
    const el = document.getElementById("readingPagination");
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
    info.textContent = `第 ${this.page + 1} / ${pages} 页`;
    const next = document.createElement("button");
    next.className = "secondary";
    next.textContent = "下一页 →";
    next.disabled = this.page >= pages - 1;
    next.onclick = () => { this.page++; this.load(); };
    el.appendChild(prev); el.appendChild(info); el.appendChild(next);
  },
};
