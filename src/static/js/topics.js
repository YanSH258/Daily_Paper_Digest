/* topics.js - 研究专题：创建/编辑/论文集合管理 */
"use strict";

const Topics = {
  current: null,
  topics: [],

  showCreate() { document.getElementById("topicCreateCard").hidden = false; },
  hideCreate() { document.getElementById("topicCreateCard").hidden = true; },

  async load() {
    if (!document.getElementById("topicCreateCard").hidden) return; // 编辑中不刷新
    try {
      const data = await API.get("/api/topics");
      this.topics = data.items || [];
      this.renderList();
    } catch (e) {
      document.getElementById("topicsList").innerHTML =
        `<div class="error-state" style="grid-column:1/-1;">${API.icon ? API.icon("alert") : ""}<strong>专题加载失败</strong><span>${API.esc(e.message)}</span><button class="secondary small-btn" onclick="Topics.load()">重试</button></div>`;
    }
  },

  async create() {
    const name = document.getElementById("topicName").value.trim();
    if (!name) return UI.toast("请输入专题名称", "error");
    try {
      await API.post("/api/topics", {
        name,
        research_question: document.getElementById("topicQuestion").value.trim(),
        notes: document.getElementById("topicNotes").value,
      });
      this.hideCreate();
      document.getElementById("topicName").value = "";
      document.getElementById("topicQuestion").value = "";
      document.getElementById("topicNotes").value = "";
      UI.toast("专题已创建", "success");
      this.load();
    } catch (e) { UI.toast("创建失败：" + e.message, "error"); }
  },

  renderList() {
    const el = document.getElementById("topicsList");
    if (!this.topics.length) {
      el.innerHTML = `
        <div class="empty-state" style="grid-column:1/-1;">
          ${API.icon ? API.icon("folder") : ""}
          <strong>还没有专题</strong>
          <span>用「新建专题」组织一个课题的论文、研究问题与待验证点。</span>
          <button class="secondary small-btn" onclick="Topics.showCreate()">新建专题</button>
        </div>`;
      return;
    }
    el.innerHTML = "";
    for (const t of this.topics) {
      const card = document.createElement("div");
      card.className = "today-card topic-card";
      card.innerHTML = `
        <button class="topic-title" onclick="Topics.open(${t.id})">${API.esc(t.name)}</button>
        ${t.research_question ? `<div class="small muted">${API.esc(t.research_question)}</div>` : ""}
        <div class="today-card-foot">
          <span class="badge">${t.paper_count} 篇</span>
          <button class="secondary small-btn" onclick="Topics.open(${t.id})">打开</button>
        </div>
      `;
      el.appendChild(card);
    }
  },

  async open(id) {
    try {
      this.current = await API.get("/api/topics/" + id);
      this.renderDetail();
    } catch (e) { UI.toast("专题加载失败：" + e.message, "error"); }
  },

  renderDetail() {
    const t = this.current;
    document.getElementById("topicsList").hidden = true;
    const el = document.getElementById("topicDetail");
    el.hidden = false;
    const papers = t.papers || [];
    el.innerHTML = `
      <div class="card">
        <div class="row" style="justify-content:space-between;align-items:flex-start;">
          <h3 style="margin:0;">${API.esc(t.name)}</h3>
          <div class="row" style="margin:0;">
            <button class="secondary small-btn" onclick="Topics.edit()">编辑</button>
            <button class="secondary small-btn danger-btn" onclick="Topics.remove()">删除专题</button>
            <button class="link-btn" onclick="Topics.back()">返回列表</button>
          </div>
        </div>
        ${t.research_question ? `<div class="today-reason"><b>研究问题</b>　${API.esc(t.research_question)}</div>` : ""}
        ${t.notes ? `<div class="small muted" style="margin-top:10px;white-space:pre-wrap;">${API.esc(t.notes)}</div>` : ""}
      </div>
      <div class="card">
        <h3>论文集合（${papers.length}）</h3>
        ${papers.length ? papers.map((a) => `
          <div class="reading-row">
            <span class="feed-card-score ${API.scoreClass ? API.scoreClass(a.relevance) : ""}">${a.relevance ? Number(a.relevance).toFixed(1) : "—"}</span>
            <div class="reading-row-main">
              <a class="reading-row-title" href="/article/${a.id}" target="_blank">${API.esc(API.cleanTitle(a.title || ""))}</a>
              <div class="small muted">${API.esc(a.journal || "")} · ${API.esc(a.topic || "")}${a.evidence_level === "FULLTEXT" ? " · 全文依据" : ""}</div>
            </div>
            <button class="secondary small-btn" onclick="Topics.removePaper(${t.id}, ${a.id})">移除</button>
          </div>`).join("")
        : '<div class="empty-state">还没有论文。在文献库勾选论文后点「加入专题」。</div>'}
      </div>
    `;
  },

  back() {
    this.current = null;
    document.getElementById("topicDetail").hidden = true;
    document.getElementById("topicsList").hidden = false;
  },

  async edit() {
    const t = this.current;
    const name = await UI.prompt({ title: "专题名称", value: t.name, confirmText: "下一步" });
    if (name === null) return;
    const q = await UI.prompt({
      title: "研究问题",
      message: "这个专题具体想解决什么？",
      value: t.research_question || "",
      confirmText: "下一步",
    });
    if (q === null) return;
    const notes = await UI.prompt({ title: "备注", value: t.notes || "", confirmText: "保存" });
    if (notes === null) return;
    try {
      await API.post("/api/topics/" + t.id, { name, research_question: q, notes });
      UI.toast("专题已更新", "success");
      this.open(t.id);
    } catch (e) { UI.toast("保存失败：" + e.message, "error"); }
  },

  async remove() {
    const ok = await UI.confirm({
      title: "删除该专题？",
      message: "只删除专题本身，不会删除文献。",
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    try {
      await API.del("/api/topics/" + this.current.id);
      this.back();
      this.load();
      UI.toast("专题已删除", "success");
    } catch (e) { UI.toast("删除失败：" + e.message, "error"); }
  },

  async removePaper(topicId, articleId) {
    try {
      await API.del(`/api/topics/${topicId}/papers/${articleId}`);
      this.open(topicId);
    } catch (e) { UI.toast("移除失败：" + e.message, "error"); }
  },

  async loadTopicOptions() {
    try {
      const data = await API.get("/api/topics");
      const sel = document.getElementById("batchTopicSelect");
      const cur = sel.value;
      sel.innerHTML = '<option value="">选择专题…</option>' +
        (data.items || []).map((t) => `<option value="${t.id}">${API.esc(t.name)}</option>`).join("");
      if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
    } catch (e) { /* 忽略 */ }
  },
};
