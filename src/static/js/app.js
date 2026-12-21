/* app.js - 视图路由、全局初始化、主题与移动端导航 */
"use strict";

const App = {
  _cursor: 0,
  _topicsTimer: null,
  _statusTimer: null,
  _stopping: false,

  async shutdownServer() {
    if (this._stopping) return;
    const ok = await UI.confirm({
      title: "停止网页服务",
      message: "确定要停止 Daily Paper Digest 网页服务进程吗？停止后当前页面将断开连接，需要重新启动服务才能再次访问。",
      confirmText: "停止服务",
      danger: true,
    });
    if (!ok) return;
    const navBtn = document.getElementById("nav-shutdown");
    const settingsBtn = document.getElementById("settingsShutdownBtn");
    const msgEl = document.getElementById("shutdownMsg");
    const setBusy = (disabled, navText, settingsText) => {
      if (navBtn) {
        navBtn.disabled = disabled;
        navBtn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-power"/></svg>${API.esc(navText)}`;
      }
      if (settingsBtn) {
        settingsBtn.disabled = disabled;
        settingsBtn.textContent = settingsText;
      }
    };
    this._stopping = true;
    setBusy(true, "正在停止…", "正在停止…");
    if (msgEl) {
      msgEl.className = "small muted";
      msgEl.textContent = "正在停止服务进程…";
    }
    try {
      await API.post("/api/server/shutdown", { confirm: true });
      if (this._topicsTimer) { clearInterval(this._topicsTimer); this._topicsTimer = null; }
      if (this._statusTimer) { clearInterval(this._statusTimer); this._statusTimer = null; }
      setBusy(true, "服务已停止", "服务已停止");
      if (msgEl) {
        msgEl.className = "small ok";
        msgEl.textContent = "服务进程已停止，可以安全关闭此标签页。";
      }
      const mainEl = document.querySelector("main");
      if (mainEl && !document.getElementById("serverStoppedBanner")) {
        const banner = document.createElement("div");
        banner.id = "serverStoppedBanner";
        banner.className = "server-stopped-banner";
        banner.setAttribute("role", "status");
        banner.textContent = "Daily Paper Digest 服务进程已停止，当前页面已断开连接，可安全关闭此标签页；如需再次使用请重新启动服务。";
        mainEl.prepend(banner);
      }
      UI.toast("服务进程已停止", "success");
    } catch (e) {
      this._stopping = false;
      setBusy(false, "停止服务", "⏻ 停止服务进程");
      if (msgEl) {
        msgEl.className = "small err";
        msgEl.textContent = e.message || "停止服务失败";
      }
      UI.toast(e.message || "停止服务失败", "error");
    }
  },
};

const Theme = {
  KEY: "dpd_theme",

  current() {
    return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  },

  apply(theme) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem(this.KEY, theme); } catch (e) { /* 本地存储不可用 */ }
    this.syncButtons();
  },

  toggle() {
    this.apply(this.current() === "dark" ? "light" : "dark");
  },

  syncButtons() {
    const dark = this.current() === "dark";
    for (const id of ["themeToggle", "themeToggleMobile"]) {
      const btn = document.getElementById(id);
      if (!btn) continue;
      btn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-${dark ? "sun" : "moon"}"/></svg>`;
      btn.setAttribute("aria-label", dark ? "切换到浅色外观" : "切换到深色外观");
      btn.setAttribute("title", dark ? "切换到浅色外观" : "切换到深色外观");
    }
  },

  init() {
    this.syncButtons();
    document.getElementById("themeToggle")?.addEventListener("click", () => this.toggle());
    document.getElementById("themeToggleMobile")?.addEventListener("click", () => this.toggle());
  },
};

const VIEW_TITLES = {
  today: "今日精选",
  explorer: "文献探索",
  database: "文献库",
  reading: "阅读清单",
  topics: "研究专题",
  trends: "趋势",
  reports: "日报与周报",
  tracking: "追踪",
  subscriptions: "订阅管理",
  tasks: "运行任务",
  settings: "设置",
};

const VIEW_LOADERS = {
  today: () => Today.load(),
  explorer: () => Explorer.load(),
  database: () => { Library.load(); Library.loadTags(); },
  reading: () => Reading.load(),
  topics: () => Topics.load(),
  trends: () => Trends.load(),
  tracking: () => Tracking.load(),
  subscriptions: () => Journals.load(),
  reports: () => Reports.load(),
  tasks: () => Tasks.loadStatus(),
  settings: () => Settings.load(),
};

function setNavOpen(open) {
  document.body.classList.toggle("nav-open", !!open);
  const btn = document.getElementById("mobileNavToggle");
  if (btn) {
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    btn.setAttribute("aria-label", open ? "关闭导航" : "打开导航");
  }
}

function showView(name) {
  if (name !== "explorer" && location.hash === "#explorer") history.replaceState(null, "", location.pathname + location.search);
  document.querySelectorAll(".view").forEach((v) => { v.hidden = true; });
  const target = document.getElementById("view-" + name);
  if (target) target.hidden = false;
  document.querySelectorAll(".nav-item[data-view]").forEach((n) => {
    const active = n.dataset.view === name;
    n.classList.toggle("active", active);
    if (active) n.setAttribute("aria-current", "page");
    else n.removeAttribute("aria-current");
  });
  document.title = `${VIEW_TITLES[name] || "控制台"} · Daily Paper Digest`;
  setNavOpen(false);
  window.scrollTo(0, 0);
  const loader = VIEW_LOADERS[name];
  if (loader) loader();
}

function init() {
  document.querySelectorAll(".nav-item[data-view]").forEach((n) => {
    n.addEventListener("click", () => showView(n.dataset.view));
  });
  document.getElementById("mobileNavToggle")?.addEventListener("click", () => {
    setNavOpen(!document.body.classList.contains("nav-open"));
  });
  document.getElementById("sidebarOverlay")?.addEventListener("click", () => setNavOpen(false));
  document.getElementById("drawerOverlay").addEventListener("click", () => Detail.close());
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (document.body.classList.contains("nav-open")) {
      setNavOpen(false);
    } else if (!document.getElementById("articleDrawer").hidden) {
      Detail.close();
    }
  });
  // 点击页面其他位置时关闭“更多操作”菜单
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.more-menu[open]").forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });

  Theme.init();
  Library.init();
  Reading.init();
  Today.init();
  initShortcuts();

  // 从 URL hash 恢复文献库筛选（分享/返回不丢状态）
  if (location.hash.length > 1 && document.getElementById("view-database")) {
    const params = new URLSearchParams(location.hash.slice(1));
    if (params.has("q")) {
      showView("database");
      document.getElementById("q").value = params.get("q") || "";
      document.getElementById("journal").value = params.get("journal") || "";
      document.getElementById("topic").value = params.get("topic") || "";
      document.getElementById("readStatusFilter").value = params.get("read_status") || "";
      const score = params.get("min_score") || "0";
      const preset = document.getElementById("scorePreset");
      const custom = document.getElementById("minScore");
      if (["0", "3", "5", "7", "8"].includes(score)) {
        if (preset) preset.value = score;
        if (custom) { custom.value = score; custom.hidden = true; }
      } else {
        if (preset) preset.value = "custom";
        if (custom) { custom.value = score || "0"; custom.hidden = false; }
      }
    }
  }

  showView(location.hash === "#explorer" ? "explorer" : "today");
  Topics.loadTopicOptions();
  App._topicsTimer = setInterval(() => Topics.loadTopicOptions(), 60000);
  Tasks.loadStatus();
  App._statusTimer = setInterval(() => {
    // 任务状态轮询：仅更新 DOM，不打扰其他视图
    if (typeof Tasks !== "undefined") Tasks.loadStatus();
  }, 5000);
}

function initShortcuts() {
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select, button, a, [contenteditable]") || e.metaKey || e.ctrlKey) return;
    if (document.getElementById("view-database").hidden) return;
    const cards = [...document.querySelectorAll("#articleCardContainer .article-feed-card, #articleTable tbody tr")];
    if (!cards.length) return;
    App._cursor = App._cursor || 0;
    if (e.key === "j" || e.key === "k") {
      App._cursor = Math.min(cards.length - 1, Math.max(0, App._cursor + (e.key === "j" ? 1 : -1)));
      cards.forEach((c, i) => c.classList.toggle("kb-focus", i === App._cursor));
      cards[App._cursor].scrollIntoView({ block: "nearest" });
    } else if (e.key === "s") {
      const el = cards[App._cursor] && cards[App._cursor].querySelector("[data-star]");
      if (el) el.click();
    } else if (e.key === "q") {
      const el = cards[App._cursor];
      const id = el && (el.dataset.id || (el.querySelector("[data-id]") || {}).dataset?.id);
      if (id) {
        fetch(`/api/articles/${id}/status`, { method: "POST",
          headers: API.headers(), body: JSON.stringify({ read_status: "queued" }) })
          .then((res) => {
            if (!res.ok) throw new Error("HTTP " + res.status);
            UI.toast("已加入待读清单", "success");
          })
          .catch((err) => UI.toast("加入失败：" + err.message, "error"));
      }
    } else if (e.key === "o") {
      const el = cards[App._cursor];
      const link = el && el.querySelector("a[href^='/article/']");
      if (link) window.open(link.getAttribute("href"), "_blank");
    }
  });
}

document.addEventListener("DOMContentLoaded", init);
