/* today.js - 今日精选：按评分分桶（优先阅读 / 值得关注 / 快速浏览 / 待核验） */
"use strict";

const Today = {
  data: null,
  expanded: new Set(),
  fallback: "",

  init() {
    // 使用本地日期（toISOString 是 UTC，跨午夜时会与库中 localtime 日期错位一天）
    const d = new Date();
    const local = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    document.getElementById("todayDate").value = local;
  },

  // 探索追踪新增：按请求的日期单独加载；切换日期后丢弃过期响应
  loadHighlights(date) {
    const box = document.getElementById("xp-today");
    if (!box) return;
    box.hidden = true;
    box.dataset.day = date;
    API.get("/api/explore?highlights=" + encodeURIComponent(date))
      .then(({ items }) => {
        if (box.dataset.day !== date || !items || !items.length) return;
        const heading = document.createElement("h3");
        heading.textContent = `追踪新增 · ${date}`;
        box.replaceChildren(heading);
        for (const hit of items) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "xp-text";
          btn.textContent = `${hit.name || "探索"} · ${Number(hit.score || 0).toFixed(1)} 分 · ${hit.title}`;
          btn.addEventListener("click", () => Explorer.showHit(hit));
          box.append(btn, document.createElement("br"));
        }
        box.hidden = false;
      })
      .catch(() => {
        if (box.dataset.day !== date) return;
        box.textContent = "暂时无法加载追踪结果";
        box.hidden = false;
      });
  },

  async load() {
    const errEl = document.getElementById("todayError");
    errEl.hidden = true;
    const requested = document.getElementById("todayDate").value;
    let date = requested;
    this.fallback = "";
    this.expanded.clear();
    this.renderLoading();
    let data = null;
    this.loadHighlights(requested);
    try {
      data = await API.get("/api/today?date=" + encodeURIComponent(date));
      // 跨天/当天未运行时今天为空：自动回退到最近一个有精选的日期（最多回看 7 天）
      if ((data.total || 0) === 0) {
        for (let i = 1; i <= 7 && (data.total || 0) === 0; i++) {
          const d = new Date();
          d.setDate(d.getDate() - i);
          const cand = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
          data = await API.get("/api/today?date=" + encodeURIComponent(cand));
          if ((data.total || 0) > 0) {
            date = cand;
            this.fallback = requested;
            document.getElementById("todayDate").value = cand;
          }
        }
      }
      this.data = data;
      this.render();
    } catch (e) {
      errEl.innerHTML =
        `${API.icon ? API.icon("alert") : ""}<strong>今日数据加载失败</strong><span>${API.esc(e.message)}</span>` +
        `<button class="secondary small-btn" onclick="Today.load()">重试</button>`;
      errEl.hidden = false;
      document.getElementById("todayOverview").innerHTML = "";
      for (const id of ["todayTop", "todayNotable", "todayBrowse", "todayProcessing"]) {
        document.getElementById(id).innerHTML = "";
      }
      for (const id of ["todayTopWrap", "todayNotableWrap", "todayBrowseWrap", "todayProcessingWrap"]) {
        document.getElementById(id).hidden = true;
      }
    }
  },

  renderLoading() {
    const skeleton = (h) => `<div class="skeleton" style="height:${h}px;border-radius:12px;"></div>`;
    document.getElementById("todayOverview").innerHTML =
      `<div style="display:flex;gap:22px;align-items:center;width:100%;">${skeleton(54)}<div style="flex:1">${skeleton(30)}</div></div>`;
    document.getElementById("todayTop").innerHTML = Array.from({ length: 6 }).map(() =>
      `<div class="today-card" style="gap:10px;">${skeleton(18)}${skeleton(12)}${skeleton(12)}${skeleton(42)}${skeleton(16)}</div>`
    ).join("");
    for (const id of ["todayTopWrap", "todayNotableWrap", "todayBrowseWrap", "todayProcessingWrap"]) {
      document.getElementById(id).hidden = true;
    }
    document.getElementById("todayTopWrap").hidden = false;
    for (const id of ["todayNotable", "todayBrowse", "todayProcessing"]) {
      document.getElementById(id).innerHTML = "";
    }
  },

  evidenceBadge(a) {
    if (a.evidence_level === "FULLTEXT") return '<span class="ev-badge ev-full">全文依据</span>';
    if (a.evidence_level === "ABSTRACT_ONLY") return '<span class="ev-badge ev-abstract">摘要依据</span>';
    if (a.evidence_level === "UNKNOWN") return '<span class="ev-badge ev-unknown">依据未知</span>';
    return '<span class="ev-badge ev-unknown">摘要依据</span>';
  },

  statusChip(a) {
    const map = { queued: ["待读", "st-queued"], reading: ["在读", "st-reading"], read: ["已读", "st-read"] };
    const s = map[a.read_status];
    return s ? `<span class="status-chip ${s[1]}">${s[0]}</span>` : "";
  },

  readAction(a) {
    if (a.read_status === "queued") return { label: "已加入待读", disabled: true };
    if (a.read_status === "reading") return { label: "在读", disabled: true };
    if (a.read_status === "read") return { label: "已读", disabled: true };
    return { label: "加入清单", disabled: false };
  },

  async queueAdd(id, btn) {
    try {
      await API.post(`/api/articles/${id}/status`, { read_status: "queued" });
      if (btn) { btn.textContent = "已加入待读"; btn.disabled = true; }
      const item = this.findItem(id);
      if (item) item.read_status = "queued";
      if (typeof UI !== "undefined") UI.toast("已加入待读清单", "success");
    } catch (e) {
      if (typeof UI !== "undefined") UI.toast("加入清单失败：" + e.message, "error");
      else alert("加入清单失败: " + e.message);
    }
  },

  findItem(id) {
    if (!this.data) return null;
    for (const key of ["top", "notable", "browse", "processing"]) {
      const hit = (this.data.buckets?.[key] || this.data[key] || []).find((a) => String(a.id) === String(id));
      if (hit) return hit;
    }
    return null;
  },

  setCount(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value ? String(value) : "";
  },

  render() {
    const d = this.data;
    document.getElementById("todayTitle").textContent = `今日精选 · ${d.date}`;

    const c = d.counts || {};
    const task = d.task || {};
    const pending = Number(c.processing || 0) || (Number(c.queued || 0) + Number(c.failed || 0));
    const notes = [];
    if (this.fallback) notes.push(`今天还没有精选，已显示最近有内容的 ${d.date}。`);
    if (c.quarantined) notes.push(`其中 ${c.quarantined} 篇已隔离（日期待核验，按设计不参与评分）`);

    document.getElementById("todayOverview").innerHTML = `
      <div class="today-overview-main">
        <div class="today-hero"><b>${d.total}</b><span>今日入库</span></div>
        <div class="today-metrics">
          <div class="today-stat top"><b>${c.top || 0}</b><span>优先阅读</span></div>
          <div class="today-stat"><b>${c.notable || 0}</b><span>值得关注</span></div>
          <div class="today-stat"><b>${c.browse || 0}</b><span>快速浏览</span></div>
          <div class="today-stat"><b>${pending}</b><span>待核验/待重试</span></div>
        </div>
        <div class="today-status"><span class="dot ${task.running ? "green" : ""}"></span>${task.running ? "任务运行中" : "任务空闲"}</div>
      </div>
      ${notes.length ? `<p class="today-note">${notes.map((n) => API.esc(n)).join(" ")}</p>` : ""}
    `;

    this.setCount("todayTopCount", (d.buckets?.top || []).length);
    this.setCount("todayNotableCount", (d.buckets?.notable || []).length);
    this.setCount("todayBrowseCount", (d.buckets?.browse || []).length);
    this.setCount("todayProcessingCount", c.processing || (d.processing || []).length);

    this.renderBucket("todayTop", d.buckets?.top || [], "card", 0);
    this.renderBucket("todayNotable", d.buckets?.notable || [], "card", 9);
    this.renderBucket("todayBrowse", d.buckets?.browse || [], "compact", 12);
    this.renderProcessing(d.processing || []);

    document.getElementById("todayTopWrap").hidden = !(d.buckets?.top || []).length;
    document.getElementById("todayNotableWrap").hidden = !(d.buckets?.notable || []).length;
    document.getElementById("todayBrowseWrap").hidden = !(d.buckets?.browse || []).length;
    document.getElementById("todayProcessingWrap").hidden = !(d.processing || []).length;
  },

  renderBucket(elId, items, mode, limit) {
    const el = document.getElementById(elId);
    if (!el) return;
    el.innerHTML = "";
    if (!items || !items.length) {
      el.innerHTML = '<div class="empty-state small">这一档今天没有文章。</div>';
      return;
    }
    const expanded = !limit || this.expanded.has(elId);
    const shown = expanded ? items : items.slice(0, limit);
    for (const a of shown) {
      if (mode === "card") el.appendChild(this.renderCard(a));
      else el.appendChild(this.renderRow(a));
    }
    if (!expanded && items.length > shown.length) {
      const wrap = document.createElement("div");
      wrap.className = "more-row";
      const btn = document.createElement("button");
      btn.className = "link-btn";
      btn.textContent = `显示其余 ${items.length - shown.length} 篇`;
      btn.onclick = () => { this.expanded.add(elId); this.render(); };
      wrap.appendChild(btn);
      el.appendChild(wrap);
    }
  },

  renderCard(a) {
    const score = Number(a.relevance || 0);
    const cls = API.scoreClass ? API.scoreClass(score) : (score >= 8 ? "high" : score >= 6 ? "mid" : "low");
    const action = this.readAction(a);
    const url = API.safeUrl ? API.safeUrl(a.url) : "";
    const icon = (name) => (API.icon ? API.icon(name, "icon-sm") : "");
    const div = document.createElement("div");
    div.className = "today-card";
    div.innerHTML = `
      <div class="today-card-head">
        <span class="feed-card-score ${cls}" title="相关性评分 0–10">${score.toFixed(1)}</span>
        <div class="feed-card-meta">
          <span class="journal-tag">${API.esc(a.journal || "未知期刊")}</span>
          <span class="topic-tag">${API.esc(a.topic || "未分类")}</span>
          <span class="date-tag">${API.esc(a.pub_date || "")}</span>
        </div>
      </div>
      <div class="today-card-title">
        <a href="/article/${a.id}">${API.esc(API.cleanTitle(a.title_zh || a.title || ""))}</a>
        ${a.title_zh ? `<div class="title-en">${API.esc(API.cleanTitle(a.title || ""))}</div>` : ""}
      </div>
      ${a.relevance_reason ? `<div class="today-reason"><b>推荐理由</b>　${API.esc(a.relevance_reason)}</div>` : ""}
      <div class="today-card-foot">
        ${this.statusChip(a)}
        ${this.evidenceBadge(a)}
        ${a.has_analysis ? `<button class="link-btn" onclick="Detail.open(${a.id})">查看解读</button>` : ""}
        <button class="secondary small-btn" onclick="Today.queueAdd(${a.id}, this)" ${action.disabled ? "disabled" : ""}>${action.label}</button>
        ${url ? `<a class="ext-link" href="${API.esc(url)}" target="_blank" rel="noopener">${icon("external")}原文</a>` : ""}
      </div>
    `;
    return div;
  },

  renderRow(a) {
    const score = Number(a.relevance || 0);
    const row = document.createElement("div");
    row.className = "today-row";
    const holdChip = a.score_status === "failed"
      ? '<span class="ev-badge ev-unknown">评分失败·将重试</span>'
      : (a.hold_reason ? `<span class="ev-badge ev-unknown">${API.esc(a.hold_reason)}</span>` : this.evidenceBadge(a));
    row.innerHTML = `
      <span class="today-row-score">${score ? score.toFixed(1) : "—"}</span>
      <a class="today-row-title" href="/article/${a.id}">${API.esc(API.cleanTitle(a.title || ""))}</a>
      <span class="journal-tag">${API.esc(a.journal || "")}</span>
      ${holdChip}
    `;
    return row;
  },

  renderProcessing(items) {
    const el = document.getElementById("todayProcessing");
    if (!el) return;
    el.innerHTML = "";
    if (!items.length) {
      el.innerHTML = '<div class="empty-state small">没有待核验或待重试的文章。</div>';
      return;
    }
    const limit = this.expanded.has("todayProcessing") ? items.length : 8;
    for (const a of items.slice(0, limit)) el.appendChild(this.renderRow(a));
    if (items.length > limit) {
      const wrap = document.createElement("div");
      wrap.className = "more-row";
      const btn = document.createElement("button");
      btn.className = "link-btn";
      btn.textContent = `显示其余 ${items.length - limit} 篇`;
      btn.onclick = () => {
        this.expanded.add("todayProcessing");
        this.renderProcessing(items);
      };
      wrap.appendChild(btn);
      el.appendChild(wrap);
    }
    const total = Number(this.data?.counts?.processing || items.length);
    if (total > items.length) {
      const note = document.createElement("p");
      note.className = "small muted processing-note";
      note.textContent = `共 ${total} 篇待核验 / 待重试，列表显示前 ${items.length} 篇。`;
      el.appendChild(note);
    }
  },
};
