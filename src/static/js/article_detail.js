/* article_detail.js - 文献详情抽屉：星标 / 标签 / 笔记 / AI 对话入口 */
"use strict";

const Detail = {
  article: null,

  open(id) {
    this._lastFocus = document.activeElement;
    document.getElementById("drawerOverlay").hidden = false;
    const drawer = document.getElementById("articleDrawer");
    drawer.hidden = false;
    drawer.scrollTop = 0;
    document.body.classList.add("modal-open");
    document.getElementById("drawerContent").innerHTML =
      '<div class="loading-state"><span class="spinner"></span>加载中…</div>';
    drawer.setAttribute("tabindex", "-1");
    drawer.focus();
    this._bindTrap(drawer);
    this.load(id);
  },

  _bindTrap(drawer) {
    if (this._onKeydown) document.removeEventListener("keydown", this._onKeydown, true);
    this._onKeydown = (event) => {
      if (event.key !== "Tab") return;
      const items = [...drawer.querySelectorAll(
        "button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])"
      )].filter((el) => !el.disabled && el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", this._onKeydown, true);
  },

  close() {
    document.getElementById("drawerOverlay").hidden = true;
    document.getElementById("articleDrawer").hidden = true;
    document.body.classList.remove("modal-open");
    if (this._onKeydown) {
      document.removeEventListener("keydown", this._onKeydown, true);
      this._onKeydown = null;
    }
    if (this._lastFocus && typeof this._lastFocus.focus === "function") this._lastFocus.focus();
    this._lastFocus = null;
    this.article = null;
    // 关闭后刷新列表（星标/标签可能已变化）
    if (typeof Library !== "undefined" && Library.loadedOnce) Library.refresh();
  },

  async load(id) {
    try {
      const a = await API.get("/api/articles/" + id);
      this.article = a;
      this.render(a);
      Chat.init(a.id);
    } catch (e) {
      document.getElementById("drawerContent").innerHTML =
        `<div class="err">详情获取失败: ${API.esc(e.message)}</div>`;
    }
  },

  tagList(a) {
    return (a.tags || "").split(",").map((t) => t.trim()).filter(Boolean);
  },

  currentTab: "analysis",

  switchTab(tabName) {
    this.currentTab = tabName;
    document.querySelectorAll(".drawer-tabs .drawer-tab").forEach(t => {
      const on = t.dataset.tab === tabName;
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".drawer-tab-pane").forEach(p => {
      p.hidden = (p.id !== `drawer-pane-${tabName}`);
    });
  },

  render(a) {
    const tags = this.tagList(a);
    const tagBadges = tags.length
      ? tags.map((t) => `<span class="tag-badge">${API.esc(t)}</span>`).join("")
      : '<span class="muted small">暂无标签</span>';

    const hasAnalysis = Boolean(a.analysis);
    const analysisLevel = a.analysis_evidence_level || a.evidence_level;
    const analysisLabel = analysisLevel === "ABSTRACT_ONLY" ? "摘要译文" : "AI 深度解读";
    const evidenceBadge = a.evidence_level === "FULLTEXT"
      ? '<span class="ev-badge ev-full">全文依据</span>'
      : (a.evidence_level === "ABSTRACT_ONLY"
          ? '<span class="ev-badge ev-abstract">摘要依据</span>'
          : '<span class="ev-badge ev-unknown">依据未知</span>');
    const icon = (name, cls = "") => (API.icon ? API.icon(name, cls) : "");
    const score = Number(a.relevance || 0);
    const scoreClass = API.scoreClass ? API.scoreClass(score) : (score >= 8 ? "high" : score >= 6 ? "mid" : "low");
    const url = API.safeUrl ? API.safeUrl(a.url) : "";
    const posted = typeof Settings !== "undefined" && Settings._zUserId
      ? `<a class="link-btn" href="https://www.zotero.org/users/${encodeURIComponent(Settings._zUserId)}/items/${API.esc(a.zotero_key)}" target="_blank" rel="noopener">Zotero 已同步</a>`
      : '<span class="badge green">Zotero 已同步</span>';

    const statusOptions = [
      ["", "未加入清单"], ["queued", "待读"], ["reading", "在读"], ["read", "已读"],
    ].map(([v, label]) =>
      `<option value="${v}" ${(a.read_status || "") === v ? "selected" : ""}>${label}</option>`
    ).join("");

    const feedback = a.relevance_feedback || "";
    document.getElementById("drawerContent").innerHTML = `
      <div class="drawer-top">
        <h3 id="drawerTitle">${API.esc(API.cleanTitle(a.title || ""))}</h3>
        <button class="drawer-close" onclick="Detail.close()" aria-label="关闭详情">${icon("x")}</button>
      </div>
      ${a.title_zh ? `<p class="drawer-title-zh">${API.esc(API.cleanTitle(a.title_zh))}</p>` : ""}

      <div class="meta-line"><strong>期刊</strong> ${API.esc(a.journal || "-")} · <strong>日期</strong> ${API.esc(a.pub_date || "-")}</div>
      <div class="meta-line"><strong>作者</strong> ${API.esc(a.authors || "-")}</div>

      <div class="drawer-actions">
        <button class="star-btn ${a.starred ? "on" : ""}" id="detailStar"
          aria-pressed="${a.starred ? "true" : "false"}" aria-label="${a.starred ? "取消收藏" : "收藏"}"
          title="${a.starred ? "取消收藏" : "收藏"}" onclick="Detail.toggleStar()">${icon("star")}</button>
        <span class="badge blue">${API.esc(a.topic || "未分类")}</span>
        <span class="feed-card-score ${scoreClass}" title="相关性评分 0–10">${score.toFixed(1)}</span>
        ${evidenceBadge}
        ${a.score_status === "failed" ? `<span class="ev-badge ev-unknown" title="${API.esc(a.score_error || "评分失败")}">评分失败·将重试</span>` : ""}
      </div>

      ${a.relevance_reason ? `<div class="today-reason"><b>推荐理由</b>　${API.esc(a.relevance_reason)}</div>` : ""}

      <div class="drawer-actions">
        <select id="detailReadStatus" onchange="Detail.saveReadStatus()" style="max-width:150px;" aria-label="阅读状态">${statusOptions}</select>
        <button class="secondary small-btn ${feedback === "relevant" ? "active-green" : ""}" onclick="Detail.saveFeedback('relevant')">有用</button>
        <button class="secondary small-btn ${feedback === "irrelevant" ? "active-red" : ""}" onclick="Detail.saveFeedback('irrelevant')">不相关</button>
        <button class="link-btn" onclick="Detail.downloadCitation('bibtex')">复制 BibTeX</button>
      </div>

      <div class="drawer-links">
        ${a.zotero_key ? posted : '<button class="link-btn" onclick="Detail.pushZotero()">推送 Zotero</button>'}
        <label class="checkbox small"><input type="checkbox" id="watchSeed" ${a.watched ? "checked" : ""} onchange="Detail.toggleWatch(this.checked)" /> 关注新引用</label>
        <button class="link-btn" onclick="Detail.reanalyze('abstract_translation')" title="把原摘要重新翻译为一段中文译文">重新翻译摘要</button>
        <button class="link-btn" onclick="Detail.reanalyze('fulltext_analysis')" title="先下载全文（arXiv / OA）再做深度解读">取全文并深度解读</button>
        <a class="link-btn" href="/article/${a.id}" target="_blank">完整阅读页</a>
        ${url ? `<a class="link-btn" href="${API.esc(url)}" target="_blank" rel="noopener">原文</a>` : ""}
      </div>

      <div class="drawer-tabs" role="tablist" aria-label="详情内容">
        <button class="drawer-tab ${this.currentTab === "analysis" ? "active" : ""}" data-tab="analysis" role="tab" aria-selected="${this.currentTab === "analysis"}" onclick="Detail.switchTab('analysis')">${analysisLabel}</button>
        <button class="drawer-tab ${this.currentTab === "abstract" ? "active" : ""}" data-tab="abstract" role="tab" aria-selected="${this.currentTab === "abstract"}" onclick="Detail.switchTab('abstract')">原文摘要</button>
        <button class="drawer-tab ${this.currentTab === "notes" ? "active" : ""}" data-tab="notes" role="tab" aria-selected="${this.currentTab === "notes"}" onclick="Detail.switchTab('notes')">笔记与标签</button>
      </div>

      <div class="drawer-tab-pane" id="drawer-pane-analysis" role="tabpanel" ${this.currentTab !== "analysis" ? "hidden" : ""}>
        <div class="content md analysis-content">
          ${hasAnalysis ? MarkdownLite.render(a.analysis) : `<div class="empty-state">暂无${API.esc(analysisLabel)}（未过相关性门槛或尚未运行）</div>`}
        </div>
      </div>

      <div class="drawer-tab-pane" id="drawer-pane-abstract" role="tabpanel" ${this.currentTab !== "abstract" ? "hidden" : ""}>
        <div class="abstract-box">
          <div class="content">${API.esc(a.abstract || "暂无摘要内容。")}</div>
        </div>
      </div>

      <div class="drawer-tab-pane" id="drawer-pane-notes" role="tabpanel" ${this.currentTab !== "notes" ? "hidden" : ""}>
        <div class="drawer-section">
          <h4>文献标签</h4>
          <div style="margin-bottom:8px;">${tagBadges}</div>
          <div class="editor-row">
            <input id="detailTagsInput" placeholder="逗号分隔，如：精读, 待复现" value="${API.esc(tags.join(", "))}" aria-label="文献标签" />
            <button class="secondary" onclick="Detail.saveTags()">保存标签</button>
          </div>
        </div>

        <div class="drawer-section">
          <h4>我的阅读笔记</h4>
          <textarea id="detailNote" class="note-area" placeholder="记录阅读思路、痛点、待办实验…" aria-label="阅读笔记">${API.esc(a.note || "")}</textarea>
          <div class="editor-row">
            <button class="secondary" onclick="Detail.saveNote()">保存笔记</button>
            <span id="detailNoteMsg" class="small"></span>
          </div>
        </div>
      </div>

      <div class="drawer-section drawer-chat-section">
        <h4>AI 伴读问答</h4>
        <div class="chat-box" id="chatBox">
          <div class="chat-suggestions">
            <button type="button" class="chip" onclick="Chat.askSuggestion('用通俗的语言解释一下本文的核心创新点？')">核心创新点？</button>
            <button type="button" class="chip" onclick="Chat.askSuggestion('这篇论文用到了哪些基准数据集和评估指标？')">评测与指标？</button>
            <button type="button" class="chip" onclick="Chat.askSuggestion('如果要复现该方法，主要难点和计算开销在哪里？')">复现难点？</button>
          </div>
          <div class="chat-messages" id="chatMessages">
            <div class="chat-empty">加载中…</div>
          </div>
          <div class="chat-ops">
            <span class="small muted" id="chatState"></span>
            <button class="link-btn" onclick="Chat.retry()">重新生成</button>
            <button class="link-btn" onclick="Chat.clear()">清空对话</button>
          </div>
          <div class="chat-input-row">
            <textarea id="chatInput" placeholder="问问这篇文献…（Enter 发送，Shift+Enter 换行）" aria-label="向 AI 提问"></textarea>
            <button id="chatSend">发送</button>
          </div>
        </div>
      </div>
    `;
  },

  applyUpdate(resp, msgEl, rerender = true) {
    if (!resp || !resp.ok) {
      const message = API.esc((resp && resp.error) || "保存失败");
      if (msgEl) msgEl.innerHTML = `<span class="err">${message}</span>`;
      else UI.toast(message, "error");
      return false;
    }
    this.article = resp.item;
    if (rerender) {
      this.render(resp.item);
      // 对话区被重渲染，需要重新绑定当前文献
      Chat.init(resp.item.id);
    }
    if (msgEl) msgEl.innerHTML = '<span class="ok">已保存</span>';
    return true;
  },

  async toggleStar() {
    const a = this.article;
    if (!a) return;
    try {
      const resp = await API.post(`/api/articles/${a.id}/star`, { starred: !a.starred });
      this.applyUpdate(resp);
    } catch (e) {
      UI.toast("操作失败：" + e.message, "error");
    }
  },

  async pushZotero() {
    const a = this.article;
    if (!a) return;
    try {
      const resp = await API.post(`/api/articles/${a.id}/zotero`, {});
      if (resp.ok) {
        this.article.zotero_key = resp.key;
        this.render(this.article);
        UI.toast(resp.already ? "该文献已在 Zotero 中" : "已推送到 Zotero", "success");
      } else UI.toast(resp.error || "推送失败", "error");
    } catch (e) { UI.toast("推送失败：" + e.message, "error"); }
  },

  async reanalyze(mode = "abstract_translation") {
    const a = this.article;
    if (!a) return;
    const fulltext = mode === "fulltext_analysis";
    const modeText = fulltext ? "先获取全文（arXiv / OA 可自动下载），再做 AI 深度解读" : "把原摘要重新翻译为一段中文译文";
    const ok = await UI.confirm({
      title: "运行 AI 解读？",
      message: `《${API.cleanTitle(a.title || "").slice(0, 40)}…》\n${modeText}\n将调用 LLM，约 30–120 秒。`,
      confirmText: "开始",
    });
    if (!ok) return;
    // 简单忙碌提示：替换解读 Tab 内容
    const pane = document.getElementById("drawer-pane-analysis");
    if (pane) pane.innerHTML = `<div class="small muted" style="padding:20px 0;">🔄 ${fulltext ? "AI 深度解读" : "摘要翻译"}运行中（约 30-90 秒），请勿关闭…</div>`;
    this.switchTab("analysis");
    try {
      const resp = await API.post(`/api/articles/${a.id}/reanalyze`, {
        mode, fetch_fulltext: fulltext,
      });
      if (resp.ok) {
        this.article = resp.item;
        this.render(resp.item);
        Chat.init(resp.item.id);
        this.switchTab("analysis");
      } else {
        if (pane) pane.innerHTML = `<div class="err" style="padding:12px 0;">${API.esc(resp.error || "解读失败")}</div>`;
      }
    } catch (e) {
      if (pane) pane.innerHTML = `<div class="err" style="padding:12px 0;">${API.esc(e.message)}</div>`;
    }
  },

  async toggleWatch(active) {
    const a = this.article;
    if (!a) return;
    try {
      await API.post(`/api/articles/${a.id}/watch`, { active });
      a.watched = !!active;
    } catch (e) { UI.toast("操作失败：" + e.message, "error"); }
  },

  async saveReadStatus() {
    const a = this.article;
    if (!a) return;
    const status = document.getElementById("detailReadStatus").value;
    try {
      const resp = await API.post(`/api/articles/${a.id}/status`, { read_status: status });
      this.applyUpdate(resp, null, false);
    } catch (e) {
      UI.toast("更新失败：" + e.message, "error");
    }
  },

  async saveFeedback(feedback) {
    const a = this.article;
    if (!a) return;
    const next = a.relevance_feedback === feedback ? "" : feedback;
    try {
      const resp = await API.post(`/api/articles/${a.id}/feedback`, { feedback: next });
      this.applyUpdate(resp);
    } catch (e) {
      UI.toast("反馈失败：" + e.message, "error");
    }
  },

  async downloadCitation(fmt) {
    try {
      const res = await fetch(`/api/articles/${this.article.id}/citation?format=${fmt}`);
      if (!res.ok) throw new Error("HTTP " + res.status);
      const text = await res.text();
      try {
        await navigator.clipboard.writeText(text);
        UI.toast(`${fmt.toUpperCase()} 已复制到剪贴板`, "success");
      } catch (e) {
        const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `citation.${fmt}`;
        a.click();
        URL.revokeObjectURL(a.href);
      }
    } catch (e) {
      UI.toast("导出失败：" + e.message, "error");
    }
  },

  async saveTags() {
    const a = this.article;
    if (!a) return;
    const raw = document.getElementById("detailTagsInput").value;
    const tags = raw.split(",").map((t) => t.trim()).filter(Boolean);
    try {
      const resp = await API.post(`/api/articles/${a.id}/tags`, { tags });
      this.applyUpdate(resp);
    } catch (e) {
      UI.toast("保存失败：" + e.message, "error");
    }
  },

  async saveNote() {
    const a = this.article;
    if (!a) return;
    const msgEl = document.getElementById("detailNoteMsg");
    msgEl.textContent = "保存中...";
    try {
      const resp = await API.post(`/api/articles/${a.id}/note`, {
        note: document.getElementById("detailNote").value,
      });
      // 不重渲染，保持输入焦点
      this.applyUpdate(resp, msgEl, false);
    } catch (e) {
      msgEl.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },
};
