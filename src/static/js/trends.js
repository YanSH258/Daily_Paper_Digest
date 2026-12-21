/* trends.js - 趋势视图：纯 CSS 条形图 */
"use strict";

const Trends = {
  async load() {
    try {
      const d = await API.get("/api/stats/trends?months=8");
      this.renderMonthly(d.monthly || []);
      this.renderBars("trendJournals", (d.journals || []).map((j) => ({
        label: j.journal, value: j.total,
        sub: `模型相关 ${j.model_relevant}/${j.model_scored} · 手动 ${j.manual_scored} · 来源未标记 ${j.unknown_scored}`,
      })));
      this.renderBars("trendVia", (d.discovered_via || []).map((v) => ({
        label: ({ rss: "RSS 订阅", citation_watch: "引文追踪", author_watch: "作者追踪",
                  openalex_query: "OpenAlex 检索" }[v.via]) || v.via,
        value: v.count, sub: "",
      })));
      this.renderBars("trendRead", (d.read_status || []).map((r) => ({
        label: r.status, value: r.count, sub: "",
      })));
    } catch (e) {
      const html = `<div class="error-state">${API.icon ? API.icon("alert") : ""}<strong>趋势数据加载失败</strong><span>${API.esc(e.message)}</span><button class="secondary small-btn" onclick="Trends.load()">重试</button></div>`;
      for (const id of ["trendMonthly", "trendJournals", "trendVia", "trendRead"]) {
        const el = document.getElementById(id);
        if (el) el.innerHTML = html;
      }
    }
  },

  renderMonthly(rows) {
    const el = document.getElementById("trendMonthly");
    if (!rows.length) { el.innerHTML = '<div class="empty-state">暂无数据。</div>'; return; }
    const max = Math.max(...rows.map((r) => r.total)) || 1;
    el.innerHTML = rows.slice().reverse().map((r) => `
      <div class="trend-item">
        <div class="trend-row">
          <span class="trend-label mono">${API.esc(r.month)}</span>
          <div class="trend-track">
            <div class="trend-fill" style="width:${Math.round(r.total / max * 100)}%;"></div>
            <div class="trend-fill accent" style="width:${Math.round((r.model_relevant || 0) / max * 100)}%;"></div>
          </div>
          <span class="trend-value">${r.total} 篇</span>
        </div>
        <div class="trend-sub">模型相关 ${r.model_relevant || 0}/${r.model_scored || 0} · 手动 ${r.manual_scored || 0} · 来源未标记 ${r.unknown_scored || 0}</div>
      </div>`).join("");
  },

  renderBars(elId, items) {
    const el = document.getElementById(elId);
    if (!items.length) { el.innerHTML = '<div class="empty-state">暂无数据。</div>'; return; }
    const max = Math.max(...items.map((i) => i.value)) || 1;
    el.innerHTML = items.map((i) => `
      <div class="trend-item">
        <div class="trend-row">
          <span class="trend-label" title="${API.esc(i.label)}">${API.esc(i.label)}</span>
          <div class="trend-track"><div class="trend-fill" style="width:${Math.round(i.value / max * 100)}%;"></div></div>
          <span class="trend-value">${i.value}</span>
        </div>
        ${i.sub ? `<div class="trend-sub">${API.esc(i.sub)}</div>` : ""}
      </div>`).join("");
  },
};
