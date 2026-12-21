/* settings.js - 设置视图：在线编辑写回 config.yaml（保留注释） */
"use strict";

const Settings = {
  /** 密钥类输入框的公共属性：关闭浏览器 / 密码管理器的自动填充。
   *  保存后表单会重绘，密码管理器会把旧 Key 回填进空的输入框，随后的探测和测试就又
   *  用回旧 Key，看起来像"保存失败"；再点保存还会把旧 Key 写回配置。 */
  SECRET_ATTRS: 'autocomplete="off" autocapitalize="off" spellcheck="false" '
    + 'data-lpignore="true" data-1p-ignore data-bwignore',

  fieldRow(label, inner) {
    // 用控件 id 关联 label，点击字段名即可聚焦输入框 / 切换开关
    const idMatch = String(inner).match(/id="([^"]+)"/);
    const forAttr = idMatch ? ` for="${idMatch[1]}"` : "";
    return `<div class="field"><label${forAttr}>${API.esc(label)}</label>${inner}</div>`;
  },

  render(c) {
    const f = c.fetcher || {};
    const out = c.output || {};
    const sched = c.scheduler || {};
    const zot = c.zotero || {};
    const track = c.tracking || {};
    const llm = c.llm || {};
    const known = llm.providers || {};
    const knownNames = Object.keys(known);
    const dg = c.digest || {};
    const tGroups = c.topic_groups || [];
    const tGroupsText = tGroups.map((g) => `${g.name}: ${(g.keywords || []).join(", ")}`).join("\n");
    this._zUserId = zot.user_id || "";

    // 脏字段基准：记录本次加载时各字段的值，save() 只提交有变化的部分，
    // 避免旧页面上一次无关的保存把其他窗口/手改过的配置覆盖回去（丢失更新）。
    this._loaded = {
      "llm.provider": llm.provider || "",
      "llm.base_url": llm.base_url || "",
      "llm.model": llm.model || "",
      "relevance_threshold": Number(c.relevance_threshold ?? 4),
      "research_topics": (c.research_topics || []),
      "fetcher.use_browser": !!f.use_browser,
      "fetcher.max_articles_per_journal": Number(f.max_articles_per_journal ?? 100),
      "fetcher.date_filter_days": Number(f.date_filter_days ?? 3),
      "processing.max_score_articles_per_run": Number((c.processing || {}).max_score_articles_per_run ?? 100),
      "output.email_enabled": !!out.email_enabled,
      "output.email_recipients": (out.email_recipients || []),
      "output.email_smtp_server": out.email_smtp_server || "",
      "output.email_smtp_port": Number(out.email_smtp_port ?? 465),
      "output.email_username": out.email_username || "",
      "output.feishu_enabled": !!out.feishu_enabled,
      "output.feishu_webhook": "",  // 已存 webhook 不回显，基准即表单空值
      "scheduler.run_time": sched.run_time || "08:00",
      "scheduler.timezone": sched.timezone || "UTC",
      "web.protect_read": !!(c.web && c.web.protect_read),
      "web.enable_scheduler": !!(c.web && c.web.enable_scheduler),
      "zotero.enabled": !!zot.enabled,
      "zotero.user_id": zot.user_id || "",
      "zotero.collection": zot.collection || "",
      "zotero.include_note": !!zot.include_note,
      "zotero.attach_oa_pdf": !!zot.attach_oa_pdf,
      "tracking.enabled": !!track.enabled,
      "tracking.citation_check_days": Number(track.citation_check_days ?? 3),
      "tracking.author_check_days": Number(track.author_check_days ?? 3),
      "digest.categories": dg.categories !== false,
      // 快照与保存走同一个解析函数，保证未编辑时逐字相等（不触发提交）
      "topic_groups": this.parseTopicGroups(tGroupsText).groups,
    };

    // 提供方下拉：当前值 + 常见默认项 + 已保存的提供方；"新建"入口保留自定义命名
    const providerNames = [...new Set([llm.provider, "deepseek", "qwen", ...knownNames].filter(Boolean))];
    const providerOptions = providerNames.map((name) =>
      `<option value="${API.esc(name)}"${name === llm.provider ? " selected" : ""}>${API.esc(name)}${known[name] ? "" : "（未配置）"}</option>`
    ).join("");
    const currentModel = llm.model || "";

    return `
      <div class="card"><h3>模型</h3>
        ${this.fieldRow("提供方", `<select id="s_provider" onchange="Settings.onProviderChange()">${providerOptions}
            <option value="__custom__">新建提供方…</option></select>
          <input id="s_provider_custom" style="display:none;" placeholder="输入新提供方名，如 siliconflow" />`)}
        ${this.fieldRow("Base URL", `<input id="s_baseurl" value="${API.esc(llm.base_url || "")}" placeholder="https://api.deepseek.com 等任意 OpenAI 兼容地址" oninput="Settings.onBaseUrlInput()" onblur="Settings.maybeAutoFetchModels()" />`)}
        ${this.fieldRow("模型名", `<select id="s_model" onchange="Settings.onModelSelectChange()">
            ${currentModel
              ? `<option value="${API.esc(currentModel)}" selected>${API.esc(currentModel)}</option>`
              : `<option value="" selected>—— 填好 Base URL 后自动加载 ———</option>`}
            <option value="__custom__">手动输入模型名…</option></select>
          <input id="s_model_custom" style="display:none;" placeholder="输入模型名" />
          <button type="button" class="secondary small-btn" onclick="Settings.fetchModels()">刷新模型</button>`)}
        ${this.fieldRow("API Key", `<input id="s_apikey" type="password" ${this.SECRET_ATTRS} placeholder="${llm.api_key_set ? "已配置（" + API.esc(llm.api_key_masked) + "），留空保持不变" : "未配置，请输入"}" oninput="Settings.onApiKeyInput()" onblur="Settings.maybeAutoFetchModels()" />`)}
        <div class="row" style="margin-top:12px;">
          <button class="secondary" onclick="Settings.testLLM()">测试连接</button>
          <span id="llmTestMsg" class="small"></span>
        </div>
        <p class="small" style="margin:10px 0 0;">提供方下拉选择，可新建任意名称；Base URL 填 OpenAI 兼容接口地址，填好后自动探测该端点的可用模型（也可点「刷新模型」），模型直接在下拉框里选，也可以手动输入。测试连接按当前表单值实测一次对话接口（Key 留空时用已保存的 Key）。</p>
      </div>
      <div class="card"><h3>相关性过滤</h3>
        ${this.fieldRow("阈值（0-10）", `<input id="s_threshold" type="number" min="0" max="10" step="0.5" value="${API.esc(c.relevance_threshold ?? 4)}" />`)}
        ${this.fieldRow("研究方向（每行一个）", `<textarea id="s_topics" rows="7">${API.esc((c.research_topics || []).join("\n"))}</textarea>`)}
      </div>
      <div class="card"><h3>日报选择</h3>
        ${this.fieldRow("领域类别选择", `<label class="small"><input id="s_digest_cat" type="checkbox" ${dg.categories !== false ? "checked" : ""} /> 按领域类别加分与配额选择日报</label>`)}
        <p class="small" style="margin:0 0 8px;">内置类别偏向计算材料方向（MLIP/DFT/AI 材料）。关闭后日报按相关性+新鲜度选择，适合其他领域；分类标签仍会展示。<span class="err">${dg.category_limits_configured && dg.categories === false ? "注意：config.yaml 里配置了 category_limits/quotas，需先删除才能启用中性模式。" : ""}</span></p>
        ${this.fieldRow("子方向分组（每行：名称: 关键词1, 关键词2）", `<textarea id="s_tgroups" rows="4" placeholder="催化 / 反应机理: catalysis, photocatalysis">${API.esc(tGroupsText)}</textarea>`)}
        <p class="small" style="margin:0 0 8px;">留空 = 使用内置分组。只影响文章标签、推送分组与筛选下拉，不影响相关性评分。</p>
      </div>
      <div class="card"><h3>抓取</h3>
        ${this.fieldRow("浏览器渲染", `<label class="small"><input id="s_browser" type="checkbox" ${f.use_browser ? "checked" : ""} /> 启用</label>`)}
        ${this.fieldRow("每刊上限（篇）", `<input id="s_maxart" type="number" min="1" value="${API.esc(f.max_articles_per_journal ?? 100)}" />`)}
        ${this.fieldRow("日期过滤（天）", `<input id="s_datedays" type="number" min="0" value="${API.esc(f.date_filter_days ?? 3)}" />`)}
        ${this.fieldRow("每轮评分预算（篇）", `<input id="s_scorebudget" type="number" min="1" max="5000" title="每轮任务最多评分的文章数；没评完的积压会在后续轮次继续处理，调大可加快清空速度" value="${API.esc((c.processing || {}).max_score_articles_per_run ?? 100)}" />`)}
        <p class="small" style="margin:0 0 8px;">评分预算=每轮任务最多评多少篇（默认 100）。每天新进文章多时，积压会按这个额度逐轮消化；调大可当轮清空，模型调用量相应增加。</p>
      </div>
      <div class="card"><h3>推送</h3>
        ${this.fieldRow("邮件", `<label class="small"><input id="s_email" type="checkbox" ${out.email_enabled ? "checked" : ""} /> 启用</label>`)}
        ${this.fieldRow("SMTP 服务器", `<input id="s_smtp_server" value="${API.esc(out.email_smtp_server || "")}" placeholder="smtp.163.com" />`)}
        ${this.fieldRow("SMTP 端口", `<input id="s_smtp_port" type="number" min="1" max="65535" value="${API.esc(out.email_smtp_port ?? 465)}" />`)}
        ${this.fieldRow("发件账号", `<input id="s_smtp_user" value="${API.esc(out.email_username || "")}" placeholder="you@163.com" />`)}
        ${this.fieldRow("授权码", `<input id="s_smtp_pass" type="password" ${this.SECRET_ATTRS} placeholder="${out.email_password_set ? "已配置（" + API.esc(out.email_password_masked) + "），留空保持不变" : "邮箱服务商处获取的 SMTP 授权码"}" />
          <label class="small" style="margin-left:8px;"><input id="s_smtp_pass_clear" type="checkbox" /> 清除</label>`)}
        ${this.fieldRow("收件人（逗号分隔）", `<input id="s_recipients" value="${API.esc((out.email_recipients || []).join(", "))}" placeholder="a@x.com, b@y.com" />`)}
        ${this.fieldRow("飞书", `<label class="small"><input id="s_feishu" type="checkbox" ${out.feishu_enabled ? "checked" : ""} /> 启用</label>`)}
        ${this.fieldRow("飞书 Webhook", `<input id="s_webhook" placeholder="${out.feishu_webhook_set ? "已配置，留空保持不变" : "启用飞书后填写"}" />`)}
        <p class="small" style="margin:10px 0 0;">授权码是邮箱服务商生成的 SMTP 专用密码（非登录密码），只保存在本机 config.yaml，不回显明文；勾选「清除」并保存可移除。</p>
      </div>
      <div class="card"><h3>Zotero</h3>
        ${this.fieldRow("推送开关", `<label class="small"><input id="s_zot_on" type="checkbox" ${zot.enabled ? "checked" : ""} /> 启用推送</label>`)}
        ${this.fieldRow("User ID", `<input id="s_zot_uid" value="${API.esc(zot.user_id || "")}" placeholder="留空自动解析" />`)}
        ${this.fieldRow("API Key", `<input id="s_zot_key" type="password" ${this.SECRET_ATTRS} placeholder="${zot.api_key_set ? "已配置，留空保持不变" : "zotero.org/settings/keys 申请"}" />`)}
        ${this.fieldRow("目标 Collection", `<input id="s_zot_coll" value="${API.esc(zot.collection || "")}" placeholder="collection key（可用测试连接查看）" />`)}
        ${this.fieldRow("附带笔记", `<label class="small"><input id="s_zot_note" type="checkbox" ${zot.include_note ? "checked" : ""} /> 推送时附阅读笔记与AI速记</label>`)}
        ${this.fieldRow("OA PDF 附件", `<label class="small"><input id="s_zot_pdf" type="checkbox" ${zot.attach_oa_pdf ? "checked" : ""} /> 尝试挂 OA PDF（PDF 存 Zotero，不存本地）</label>`)}
        <div class="row" style="margin-top:12px;">
          <button class="secondary" onclick="Settings.testZotero()">测试连接</button>
          <span id="zotTestMsg" class="small"></span>
        </div>
      </div>
      <div class="card"><h3>追踪</h3>
        ${this.fieldRow("引文/作者追踪", `<label class="small"><input id="s_track_on" type="checkbox" ${track.enabled ? "checked" : ""} /> 启用（随每日任务自动执行）</label>`)}
        ${this.fieldRow("引用检查间隔（天）", `<input id="s_track_cit" type="number" min="1" value="${API.esc(track.citation_check_days ?? 3)}" />`)}
        ${this.fieldRow("作者检查间隔（天）", `<input id="s_track_au" type="number" min="1" value="${API.esc(track.author_check_days ?? 3)}" />`)}
      </div>
      <div class="card"><h3>连接（已有 Token）</h3>
        ${this.fieldRow("输入服务端 Token", `<input id="s_connect_token" type="password" ${this.SECRET_ATTRS} placeholder="服务端已配置 Token 时，在此连接本浏览器" />
          <button type="button" class="secondary" onclick="Settings.connectToken()">连接</button>
          <span id="connectTokenMsg" class="small"></span>`)}
        <p class="small" style="margin:8px 0 0;">新浏览器 / 清空缓存后：粘贴服务端 Token 点「连接」即可继续操作，无需改服务端配置。</p>
      </div>
      <div class="card"><h3>OpenAlex（可选）</h3>
        ${this.fieldRow("OpenAlex API Key", `<input id="s_oa_key" type="password" value="" ${this.SECRET_ATTRS} placeholder="${c.openalex.api_key_set ? "已配置 " + API.esc(c.openalex.api_key_masked) + "（留空保持不变）" : "列表查询消耗额度，无 key 时很小；openalex.org 永久免费申请"}" />
          <button type="button" class="secondary small-btn" onclick="Settings.oaCredits()">查询剩余额度</button>
          <span id="oaCreditsMsg" class="small"></span>`)}
        <p class="small" style="margin:8px 0 0;">保存后立即生效（采集/追踪/摘要补全共用）。未配置 key 时也能用，只是额度很小容易 429。</p>
      </div>
      <div class="card"><h3>屏蔽名单 <span class="small muted" id="blCount"></span></h3>
        <p class="small muted" style="margin:0 0 8px;">清理低分删除的文章会记录在此，抓取时不再回流入库。误删的可在下方解除屏蔽。</p>
        <div id="blockListBox" class="small"></div>
      </div>
      <div class="card"><h3>调度</h3>
        ${this.fieldRow("定时调度", `<label class="small"><input id="s_sched_enable" type="checkbox" ${(c.web && c.web.enable_scheduler) ? "checked" : ""} /> 启用后，服务运行期间每天在下方时间自动执行采集评分（默认关闭；错过当次不补跑）</label>`)}
        ${this.fieldRow("每日运行时间", `<input id="s_runtime" value="${API.esc(sched.run_time || "08:00")}" placeholder="08:00" />`)}
        ${this.fieldRow("调度时区", `<input id="s_timezone" value="${API.esc(sched.timezone || "UTC")}" placeholder="例如 Asia/Shanghai" />`)}
        ${this.fieldRow("启用 API Token（可选）", `<input id="s_token" type="password" value="" ${this.SECRET_ATTRS} placeholder="${c.web.api_token_set ? "已配置（留空保持不变）" : "本机自用可留空；需要时填写并保存"}" />
          ${c.web.api_token_set ? '<button type="button" class="secondary small-btn" onclick="Settings.clearToken()">清除 Token</button>' : ""}`)}
        ${this.fieldRow("保护读取", `<label class="small"><input id="s_protect" type="checkbox" ${c.web.protect_read ? "checked" : ""} /> 开启后 GET 接口也需 Token（默认关闭，仅本机使用无需打开）</label>`)}
        <p class="small" style="margin:8px 0 0;">默认不启用 Token，写操作可直接用。若把服务暴露到局域网/公网，建议填写 Token 并保存，浏览器会自动记住。配置文件：<span class="mono">${API.esc(c.config_path)}</span></p>
      </div>
    `;
  },

  /** 读取当前表单里的提供方名（下拉或"新建"输入框） */
  getProvider() {
    const sel = document.getElementById("s_provider");
    if (!sel) return "";
    if (sel.value === "__custom__") {
      return (document.getElementById("s_provider_custom")?.value ?? "").trim();
    }
    return (sel.value || "").trim();
  },

  /** 读取当前表单里的模型名（下拉或"手动输入"框） */
  getModelValue() {
    const sel = document.getElementById("s_model");
    if (!sel) return "";
    if (sel.value === "__custom__") {
      return (document.getElementById("s_model_custom")?.value ?? "").trim();
    }
    return (sel.value || "").trim();
  },

  onProviderChange() {
    // 切换提供方（下拉）：回填该提供方已保存的 base_url / model；选"新建"时显示名称输入框
    const sel = document.getElementById("s_provider");
    if (!sel) return;
    const customEl = document.getElementById("s_provider_custom");
    if (sel.value === "__custom__") {
      if (customEl) { customEl.style.display = ""; customEl.focus(); }
      this._fillProviderFields("");  // 新提供方：清空待填
    } else {
      if (customEl) customEl.style.display = "none";
      this._fillProviderFields(sel.value);
    }
    this.maybeAutoFetchModels();  // 切换提供方后自动探测该端点的模型
  },

  /** Base URL 输入：停顿 ~0.8s 后自动探测（避免每敲一个字符发一次请求） */
  onBaseUrlInput() {
    clearTimeout(this._urlDebounce);
    this._urlDebounce = setTimeout(() => this.maybeAutoFetchModels(), 800);
  },

  /** Key 变化后允许对同一 URL 重新探测 */
  onApiKeyInput() {
    this._autoFetchSig = null;
  },

  /** 满足条件时自动探测可用模型：URL 合法且有可用 Key（表单或已保存），同址同 Key 不重复探测 */
  async maybeAutoFetchModels() {
    clearTimeout(this._urlDebounce);
    const url = (document.getElementById("s_baseurl")?.value ?? "").trim();
    if (!url || !/^https?:\/\/[^\s/]+\.[^\s/]+/i.test(url)) return;
    const formKey = (document.getElementById("s_apikey")?.value ?? "").trim();
    const provider = this.getProvider();
    const saved = this.cached && this.cached.llm && this.cached.llm.providers
      ? this.cached.llm.providers[provider] : null;
    if (!formKey && !(saved && saved.api_key_set)) return;  // 无 Key 可用，探测必然失败，保持安静
    const sig = `${url}|${formKey ? "form-key" : `saved:${provider}`}`;
    if (sig === this._autoFetchSig || this._fetchInFlight) return;
    this._autoFetchSig = sig;
    await this.fetchModels(true);
  },

  onModelSelectChange() {
    const sel = document.getElementById("s_model");
    const customEl = document.getElementById("s_model_custom");
    if (!sel || !customEl) return;
    if (sel.value === "__custom__") { customEl.style.display = ""; customEl.focus(); }
    else customEl.style.display = "none";
  },

  /** 重建模型下拉：current 作为当前选项（不在列表时带"不在列表中"标记便于发现） */
  _setModelOptions(current, models = []) {
    const sel = document.getElementById("s_model");
    if (!sel) return;
    current = (current || "").trim();
    let opts = models.map((m) =>
      `<option value="${API.esc(m)}"${m === current ? " selected" : ""}>${API.esc(m)}</option>`).join("");
    if (current && !models.includes(current)) {
      opts = `<option value="${API.esc(current)}" selected>${API.esc(current)}（不在列表中）</option>` + opts;
    }
    if (!opts) {
      opts = `<option value="" selected>—— 点击「获取可用模型」加载 ———</option>`;
    }
    sel.innerHTML = opts + `<option value="__custom__">手动输入模型名…</option>`;
    this.onModelSelectChange();
  },

  _fillProviderFields(name) {
    const known = this.cached && this.cached.llm && this.cached.llm.providers
      ? this.cached.llm.providers[name] : null;
    const baseUrlEl = document.getElementById("s_baseurl");
    const keyEl = document.getElementById("s_apikey");
    if (!baseUrlEl || !keyEl) return;
    if (known) {
      baseUrlEl.value = known.base_url || "";
      this._setModelOptions(known.model || "");
      keyEl.value = "";
      keyEl.placeholder = known.api_key_set ? "该提供方已配置 key，留空保持不变" : "未配置，请输入";
    } else {
      baseUrlEl.value = "";
      this._setModelOptions("");
      keyEl.value = "";
      keyEl.placeholder = "未配置，请输入";
    }
  },

  /** 把服务端回传的 Key 掩码 / 来源拼成说明：让用户看清这次用的是输入框里的 Key 还是已保存的 Key */
  keyNote(data) {
    if (!data || !data.api_key_masked) return "";
    return `Key ${API.esc(data.api_key_masked)}（${data.api_key_source === "form" ? "输入框" : "已保存"}）`;
  },

  /** 模型探测与「测试连接」共用同一条提示：记下请求序号，只显示最后发起的那次结果。
   *  点测试时输入框失焦会同时触发自动探测，后返回的不得覆盖用户主动点的测试结果。 */
  _llmStatusSeq: 0,

  async testLLM() {
    const msgEl = document.getElementById("llmTestMsg");
    const seq = (this._llmStatusSeq = (this._llmStatusSeq || 0) + 1);
    msgEl.textContent = "测试中（最长 25 秒）...";
    try {
      const data = await API.post("/api/llm/test", {
        provider: this.getProvider(),
        base_url: (document.getElementById("s_baseurl")?.value ?? "").trim(),
        model: this.getModelValue(),
        api_key: (document.getElementById("s_apikey")?.value ?? "").trim(),
      });
      if (seq !== this._llmStatusSeq) return;
      if (data.ok) {
        const note = this.keyNote(data);
        msgEl.innerHTML = `<span class="ok">✓ 连接正常 · ${data.latency_ms}ms${note ? " · " + note : ""} · 模型回复「${API.esc(data.reply || "(空)")}」</span>`;
      } else {
        msgEl.innerHTML = `<span class="err">✗ ${API.esc(data.error || "测试失败")}</span>`;
      }
    } catch (e) {
      if (seq !== this._llmStatusSeq) return;
      msgEl.innerHTML = `<span class="err">✗ 测试失败: ${API.esc(e.message)}</span>`;
    }
  },

  /** 按 Base URL 拉取端点上可用的模型列表，填入模型下拉框（auto=自动探测时的提示措辞） */
  async fetchModels(auto = false) {
    const msgEl = document.getElementById("llmTestMsg");
    if (this._fetchInFlight) return;
    this._fetchInFlight = true;
    const seq = (this._llmStatusSeq = (this._llmStatusSeq || 0) + 1);
    const stale = () => seq !== this._llmStatusSeq;
    try {
      msgEl.textContent = auto ? "正在自动探测可用模型..." : "获取模型列表中（最长 25 秒）...";
      const data = await API.post("/api/llm/models", {
        provider: this.getProvider(),
        base_url: (document.getElementById("s_baseurl")?.value ?? "").trim(),
        api_key: (document.getElementById("s_apikey")?.value ?? "").trim(),
      });
      if (!data.ok) {
        if (!stale()) msgEl.innerHTML = `<span class="err">✗ ${API.esc(data.error || "获取失败")}</span>`;
        return;
      }
      const models = data.models || [];
      const current = this.getModelValue();
      this._setModelOptions(current, models);
      if (stale()) return;  // 用户之后又点了「测试连接」：以测试结果为准
      let msg = `✓ 获取到 ${data.count} 个可用模型，已在下拉框中可选`;
      if (current && !models.includes(current)) {
        msg += `；当前填写的「${current}」不在列表中，请重新选择`;
        msgEl.innerHTML = `<span class="err">${API.esc(msg)}</span>`;
      } else {
        msgEl.innerHTML = `<span class="ok">${API.esc(msg)}</span>`;
      }
    } catch (e) {
      if (!stale()) msgEl.innerHTML = `<span class="err">✗ 获取失败: ${API.esc(e.message)}</span>`;
    } finally {
      this._fetchInFlight = false;
    }
  },

  async testZotero() {
    const msgEl = document.getElementById("zotTestMsg");
    const val = (id) => (document.getElementById(id)?.value ?? "").trim();
    msgEl.textContent = "测试中...";
    try {
      // 带上表单里未保存的 key/uid，与 LLM 测试一致（先测后存）
      const data = await API.post("/api/zotero/test", {
        api_key: val("s_zot_key"),
        user_id: val("s_zot_uid"),
      });
      if (data.ok) {
        const names = (data.collections || []).slice(0, 8).map((c) => `${c.name}(${c.key})`).join("，");
        msgEl.innerHTML = `<span class="ok">✓ ${API.esc(data.username)}（${API.esc(String(data.user_id))}）</span>` +
          (names ? `<div class="small muted">Collections：${API.esc(names)}</div>` : "");
      } else {
        msgEl.innerHTML = `<span class="err">✗ ${API.esc(data.error || "失败")}</span>`;
      }
    } catch (e) {
      msgEl.innerHTML = `<span class="err">✗ ${API.esc(e.message)}</span>`;
    }
  },

  async reseedMetrics() {
    const ok = await UI.confirm({
      title: "重置期刊指标？",
      message: "用内置种子覆盖 journal_metrics 表，会丢失手工修改的影响因子与分区。",
      confirmText: "重置",
      danger: true,
    });
    if (!ok) return;
    const msgEl = document.getElementById("jcrMsg");
    try {
      const data = await API.post("/api/journal-metrics/reseed", {});
      if (!data.ok) throw new Error(data.error || "失败");
      msgEl.innerHTML = `<span class="ok">已重置 ${data.updated} 条内置指标</span>`;
    } catch (e) {
      msgEl.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },

  async loadBlocklist() {
    const box = document.getElementById("blockListBox");
    if (!box) return;
    try {
      const data = await API.get("/api/blocklist");
      const items = data.items || [];
      document.getElementById("blCount").textContent = items.length ? `(${items.length})` : "";
      if (!items.length) {
        box.innerHTML = '<span class="muted">暂无屏蔽记录。</span>';
        return;
      }
      const shown = items.slice(0, 50).map((b) => `
        <div class="row" style="justify-content:space-between; margin:2px 0;">
          <span class="mono small">${API.esc((b.title || b.doi || b.url || "?").slice(0, 60))}</span>
          <button class="secondary small-btn" onclick="Settings.unblock(${b.id})">解除</button>
        </div>`).join("");
      // Collapsed by default: the list regularly grows to hundreds of entries.
      box.innerHTML = `
        <details>
          <summary class="small" style="cursor:pointer;">展开查看前 ${Math.min(50, items.length)} 条${items.length > 50 ? `（其余 ${items.length - 50} 条略）` : ""}</summary>
          <div style="max-height:320px; overflow:auto; margin-top:6px;">${shown}</div>
        </details>`;
    } catch (e) {
      box.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },

  async oaCredits() {
    const msg = document.getElementById("oaCreditsMsg");
    if (!msg) return;
    msg.textContent = "查询中...";
    try {
      const d = await API.get("/api/openalex/credits");
      if (d.ok === false) throw new Error(API.errorMessage(d.error));
      msg.textContent = `剩余 ${d.credits_remaining} / ${d.credits_limit} credits（每 ${Math.round((d.resets_in_seconds || 0) / 3600)} 小时重置）`;
    } catch (e) {
      msg.textContent = "查询失败：" + API.errorMessage(e);
    }
  },

  async unblock(id) {
    try {
      await API.del("/api/blocklist/" + id);
      this.loadBlocklist();
    } catch (e) { UI.toast("解除失败：" + e.message, "error"); }
  },

  async clearToken() {
    const ok = await UI.confirm({
      title: "清除网页 API Token？",
      message: "清除后所有写操作将不再需要 Token（直到重新设置）。",
      confirmText: "清除",
      danger: true,
    });
    if (!ok) return;
    const msgEl = document.getElementById("settingsMsg");
    try {
      const data = await API.post("/api/settings", { "web.api_token_clear": true });
      if (data.ok) {
        msgEl.innerHTML = '<span class="ok">已清除 API Token（立即生效）</span>';
        API.setToken("");
        await this.load();
      } else {
        msgEl.innerHTML = `<span class="err">${API.esc(data.error || "清除失败")}</span>`;
      }
    } catch (e) {
      msgEl.innerHTML = `<span class="err">清除失败: ${API.esc(e.message)}</span>`;
    }
  },

  /** 公开接口：把已有 Token 写入本浏览器（服务端已配 Token、本机无 Token 时用） */
  async connectToken() {
    const msgEl = document.getElementById("connectTokenMsg");
    const token = (document.getElementById("s_connect_token")?.value || "").trim();
    if (!token) {
      msgEl.innerHTML = '<span class="err">请填写 Token</span>';
      return;
    }
    msgEl.textContent = "验证中...";
    try {
      const res = await fetch("/api/auth/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      const data = await res.json();
      if (!data.ok) throw new Error(data.error || "验证失败");
      API.setToken(token);
      msgEl.innerHTML = '<span class="ok">✓ 已连接，本浏览器将自动携带该 Token</span>';
      if (typeof this.load === "function") await this.load();
    } catch (e) {
      msgEl.innerHTML = `<span class="err">${API.esc(e.message)}</span>`;
    }
  },

  markDirty(dirty) {
    this._dirty = !!dirty;
    const el = document.getElementById("settingsDirty");
    if (el) el.hidden = !this._dirty;
  },

  async discard() {
    if (!this._dirty) {
      this.load();
      return;
    }
    const ok = await UI.confirm({
      title: "放弃未保存的更改？",
      message: "将重新读取 config.yaml 中的当前设置。",
      confirmText: "放弃更改",
      danger: true,
    });
    if (ok) this.load();
  },

  async load() {
    const box = document.getElementById("settingsContent");
    try {
      const c = await API.get("/api/settings");
      this.cached = c;
      box.innerHTML = this.render(c);
      box.oninput = () => this.markDirty(true);
      box.onchange = () => this.markDirty(true);
      this.markDirty(false);
      this.loadBlocklist();
    } catch (e) {
      box.innerHTML =
        `<div class="card error-state" style="grid-column:1/-1;">
          ${API.icon ? API.icon("alert") : ""}
          <strong>设置读取失败</strong>
          <span>${API.esc(e.message)}</span>
          <button class="secondary small-btn" onclick="Settings.load()">重试</button>
        </div>`;
    }
  },

  /** 解析子方向分组 textarea：每行「名称: 关键词1, 关键词2」，返回 {groups} 或 {error} */
  parseTopicGroups(text) {
    const groups = [];
    for (const line of String(text || "").split("\n")) {
      const t = line.trim();
      if (!t) continue;
      const m = t.match(/^(.+?)[:=：](.*)$/);
      const name = m ? m[1].trim() : "";
      const keywords = m ? m[2].split(/[,，]/).map((s) => s.trim()).filter(Boolean) : [];
      if (!name) return { error: `分组行「${t}」缺少名称（格式：名称: 关键词1, 关键词2）` };
      if (!keywords.length) return { error: `分组「${name}」至少需要一个关键词（逗号分隔）` };
      groups.push({ name, keywords });
    }
    return { groups };
  },

  async save() {
    const msgEl = document.getElementById("settingsMsg");
    msgEl.innerText = "保存中...";
    const val = (id) => document.getElementById(id)?.value ?? "";
    const chk = (id) => document.getElementById(id)?.checked ?? false;
    // 提供方名与后端同规则校验：空名/非法名会被后端 400，这里提前拦截给出明确提示
    const provider = this.getProvider();
    if (!provider) {
      msgEl.innerHTML = '<span class="err">提供方名不能为空：请填写「新建提供方」名称或从下拉框选择</span>';
      return;
    }
    if (!/^[A-Za-z0-9_-]{1,32}$/.test(provider)) {
      msgEl.innerHTML = '<span class="err">提供方名只能包含字母、数字、下划线、短横线（1-32 位）</span>';
      return;
    }
    // 子方向分组：逐行校验，非法行直接拦截（服务端也会 400）
    const parsedGroups = this.parseTopicGroups(val("s_tgroups"));
    if (parsedGroups.error) {
      msgEl.innerHTML = `<span class="err">${API.esc(parsedGroups.error)}</span>`;
      return;
    }
    const candidate = {
      "llm.provider": provider,
      "llm.base_url": val("s_baseurl").trim(),
      "llm.model": this.getModelValue(),
      "relevance_threshold": parseFloat(val("s_threshold")) || 0,
      "research_topics": val("s_topics").split("\n").map((s) => s.trim()).filter(Boolean),
      "digest.categories": chk("s_digest_cat"),
      "topic_groups": parsedGroups.groups,
      "fetcher.use_browser": chk("s_browser"),
      "fetcher.max_articles_per_journal": parseInt(val("s_maxart")) || 100,
      "fetcher.date_filter_days": parseInt(val("s_datedays")) || 0,
      "processing.max_score_articles_per_run": parseInt(val("s_scorebudget")) || 100,
      "output.email_enabled": chk("s_email"),
      "output.email_recipients": val("s_recipients").split(",").map((s) => s.trim()).filter(Boolean),
      "output.feishu_enabled": chk("s_feishu"),
      "output.feishu_webhook": val("s_webhook").trim(),
      "scheduler.run_time": val("s_runtime").trim(),
      "scheduler.timezone": val("s_timezone").trim(),
    };
    // SMTP：服务器/账号已填写才提交；授权码留空 = 不修改，勾选「清除」= 显式移除
    const smtpServer = val("s_smtp_server").trim();
    if (smtpServer) candidate["output.email_smtp_server"] = smtpServer;
    const smtpPort = parseInt(val("s_smtp_port"));
    if (smtpPort) candidate["output.email_smtp_port"] = smtpPort;
    const smtpUser = val("s_smtp_user").trim();
    if (smtpUser) candidate["output.email_username"] = smtpUser;
    const smtpPass = val("s_smtp_pass").trim();
    if (chk("s_smtp_pass_clear")) candidate["output.email_password_clear"] = true;
    else if (smtpPass) candidate["output.email_password"] = smtpPass;
    // Token 留空 = 不修改；输入新值则提交，并同步写入浏览器，之后写操作自动带上
    const newToken = val("s_token").trim();
    if (newToken) candidate["web.api_token"] = newToken;
    candidate["web.protect_read"] = chk("s_protect");
    candidate["web.enable_scheduler"] = chk("s_sched_enable");
    candidate["zotero.enabled"] = chk("s_zot_on");
    candidate["zotero.user_id"] = val("s_zot_uid").trim();
    const zotKey = val("s_zot_key").trim();
    if (zotKey) candidate["zotero.api_key"] = zotKey;
    candidate["zotero.collection"] = val("s_zot_coll").trim();
    candidate["zotero.include_note"] = chk("s_zot_note");
    candidate["zotero.attach_oa_pdf"] = chk("s_zot_pdf");
    const oaKey = val("s_oa_key").trim();
    if (oaKey) candidate["openalex.api_key"] = oaKey;
    candidate["tracking.enabled"] = chk("s_track_on");
    candidate["tracking.citation_check_days"] = parseInt(val("s_track_cit")) || 3;
    candidate["tracking.author_check_days"] = parseInt(val("s_track_au")) || 3;

    // 脏字段过滤：只提交与本次加载快照不同的字段（丢失更新防护）。
    // 无快照（如测试直接调用）时保持旧行为：全量提交。
    const apiKey = val("s_apikey").trim();
    let payload = candidate;
    const loaded = this._loaded;
    if (loaded) {
      payload = {};
      for (const [k, v] of Object.entries(candidate)) {
        if (!(k in loaded) || JSON.stringify(v) !== JSON.stringify(loaded[k])) payload[k] = v;
      }
      if ("research_topics" in payload && payload["research_topics"].length === 0
          && loaded["research_topics"].length > 0) {
        const ask = typeof UI !== "undefined"
          ? await UI.confirm({
              title: "清空研究方向？",
              message: "相关性评分会失去参照。确定保存吗？",
              confirmText: "仍然保存",
              danger: true,
            })
          : confirm("研究方向将被清空，相关性评分会失去参照。确定保存吗？");
        if (!ask) {
          msgEl.innerText = "已取消保存。";
          return;
        }
      }
    }
    // 密钥类字段：留空 = 保持不变，不参与 diff，填了才提交
    if (apiKey) payload["llm.api_key"] = apiKey;
    if (loaded && !Object.keys(payload).length) {
      msgEl.innerHTML = '<span class="ok">没有修改任何设置。</span>';
      if (this.markDirty) this.markDirty(false);
      return;
    }
    try {
      const data = await API.post("/api/settings", payload);
      if (data.ok) {
        let msg = `已保存：${(data.changed || []).join(", ")}`;
        if (data.warning) msg += `（注意：${data.warning}）`;
        if (newToken) API.setToken(newToken);
        msgEl.innerHTML = `<span class="ok">${API.esc(msg)}</span>`;
        if (this.markDirty) this.markDirty(false);
        await this.load();
        // 提交了 Key 时回显落盘 Key 的掩码：浏览器自动填充可能把旧 Key 回填进重绘后的
        // 输入框，掩码让用户能核对"保存下来的是哪把"
        if (payload["llm.api_key"]) {
          msg += `；API Key 现为 ${this.cached?.llm?.api_key_masked || "（空）"}`;
          msgEl.innerHTML = `<span class="ok">${API.esc(msg)}</span>`;
        }
      } else {
        msgEl.innerHTML = `<span class="err">${API.esc(data.error || "保存失败")}</span>`;
      }
    } catch (e) {
      msgEl.innerHTML = `<span class="err">保存失败: ${API.esc(e.message)}</span>`;
    }
  },
};
