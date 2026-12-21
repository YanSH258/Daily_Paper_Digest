// 设置页密钥框反馈检查：
//   1. 密钥类输入框关闭浏览器 / 密码管理器自动填充——保存后表单重绘，密码管理器会把旧 Key
//      回填进空的输入框，随后的探测和测试又用回旧 Key，看起来像"保存失败"；
//   2. 提交了新 Key 时，保存成功提示回显落盘 Key 的掩码，便于核对保存的是哪把；
//   3. 测试连接的成功提示说明用的是输入框里的 Key 还是已保存的 Key；
//   4. 自动探测与「测试连接」共用一条提示：点测试时失焦触发的探测后返回，不得覆盖测试结果。
// 运行：node tests/settings_key_feedback_checks.cjs
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const src = fs.readFileSync(path.join(__dirname, '../src/static/js/settings.js'), 'utf8');
const extract = (re) => {
  const m = src.match(re);
  assert.ok(m, `failed to extract ${re}`);
  return m[0];
};
const secretAttrsSrc = extract(/  SECRET_ATTRS: '[\s\S]*?',\n/);
const fieldRowSrc = extract(/  fieldRow\(label, inner\) \{[\s\S]*?\n  \},/);
const renderSrc = extract(/  render\(c\) \{[\s\S]*?\n  \},/);
const parseGroupsSrc = extract(/  parseTopicGroups\(text\) \{[\s\S]*?\n  \},/);
const saveSrc = extract(/  async save\(\) \{[\s\S]*?\n  \},/);
const keyNoteSrc = extract(/  keyNote\(data\) \{[\s\S]*?\n  \},/);
const testLLMSrc = extract(/  async testLLM\(\) \{[\s\S]*?\n  \},/);
const fetchModelsSrc = extract(/  async fetchModels\(auto = false\) \{[\s\S]*?\n  \},/);

// 与 api.js 的 API.esc 一致
const esc = (s) => (s ?? '').toString().replace(/[&<>"']/g, (ch) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

const SETTINGS = {
  fetcher: { use_browser: false, max_articles_per_journal: 100, date_filter_days: 3 },
  processing: { max_score_articles_per_run: 100 },
  scheduler: { run_time: '08:00', timezone: 'Asia/Shanghai' },
  zotero: { enabled: false, user_id: '', collection: '', include_note: true, attach_oa_pdf: true, api_key_set: false },
  tracking: { enabled: true, citation_check_days: 3, author_check_days: 3 },
  llm: {
    provider: 'agent2api', model: 'm', base_url: 'https://gw.example.com/v1',
    api_key_set: true, api_key_masked: 'sk-o****798d', providers: {},
  },
  openalex: { api_key_set: false, api_key_masked: '' },
  web: { protect_read: false, enable_scheduler: false, api_token_set: false },
  digest: { categories: true, category_limits_configured: false },
  topic_groups: [],
  relevance_threshold: 4,
  research_topics: ['机器学习势函数'],
  output: { email_enabled: false, email_recipients: [], feishu_enabled: false },
};

function makeContext({ settings = SETTINGS, overrides = {}, post, loadMask = '' } = {}) {
  const els = new Map(Object.entries({
    s_baseurl: { value: settings.llm.base_url || '' },
    s_apikey: { value: '' },
    s_threshold: { value: String(settings.relevance_threshold ?? 4) },
    s_topics: { value: (settings.research_topics || []).join('\n') },
    s_digest_cat: { checked: true },
    s_tgroups: { value: '' },
    s_browser: { checked: false },
    s_maxart: { value: '100' },
    s_datedays: { value: '3' },
    s_scorebudget: { value: '100' },
    s_email: { checked: false },
    s_recipients: { value: '' },
    s_feishu: { checked: false },
    s_webhook: { value: '' },
    s_runtime: { value: '08:00' },
    s_timezone: { value: 'Asia/Shanghai' },
    s_smtp_server: { value: '' },
    s_smtp_port: { value: '465' },
    s_smtp_user: { value: '' },
    s_smtp_pass: { value: '' },
    s_smtp_pass_clear: { checked: false },
    s_token: { value: '' },
    s_protect: { checked: false },
    s_sched_enable: { checked: false },
    s_zot_on: { checked: false },
    s_zot_uid: { value: '' },
    s_zot_key: { value: '' },
    s_zot_coll: { value: '' },
    s_zot_note: { checked: true },
    s_zot_pdf: { checked: true },
    s_oa_key: { value: '' },
    s_track_on: { checked: true },
    s_track_cit: { value: '3' },
    s_track_au: { value: '3' },
    settingsMsg: { innerText: '', innerHTML: '' },
    llmTestMsg: { textContent: '', innerHTML: '' },
  }));
  for (const [id, v] of Object.entries(overrides)) els.set(id, { ...(els.get(id) || {}), ...v });

  const posted = [];
  const context = {
    document: { getElementById: (id) => els.get(id) || { value: '', checked: false } },
    UI: { confirm: async () => true },
    API: {
      esc,
      setToken: () => {},
      post: async (url, body) => {
        posted.push({ url, body });
        return post ? post(url, body) : { ok: true, changed: Object.keys(body || {}) };
      },
    },
    console,
  };
  vm.createContext(context);
  vm.runInContext(
    `globalThis.Settings = { ${secretAttrsSrc} ${fieldRowSrc} ${parseGroupsSrc} ${keyNoteSrc}
       getProvider: () => 'agent2api', getModelValue: () => 'm', ${renderSrc} ${saveSrc} ${testLLMSrc} ${fetchModelsSrc} };`,
    context,
  );
  const S = context.Settings;
  S.load = async () => { S.cached = { llm: { api_key_masked: loadMask } }; };
  S._setModelOptions = () => {};
  const html = S.render(settings);  // render() 负责写入 this._loaded 快照
  return { S, els, html, getPosted: () => posted };
}

(async () => {
  // 1. 六个密钥类输入框都关闭自动填充（浏览器 + 常见密码管理器扩展）
  {
    const { html } = makeContext();
    const tags = html.match(/<input[^>]*type="password"[^>]*>/g) || [];
    const ids = tags.map((t) => t.match(/id="([^"]+)"/)[1]).sort();
    assert.deepEqual(ids, ['s_apikey', 's_connect_token', 's_oa_key', 's_smtp_pass', 's_token', 's_zot_key']);
    for (const tag of tags) {
      const id = tag.match(/id="([^"]+)"/)[1];
      assert.match(tag, /autocomplete="off"/, `${id} 应关闭自动填充`);
      assert.match(tag, /data-lpignore="true"/, `${id} 应让 LastPass 忽略`);
      assert.match(tag, /data-1p-ignore/, `${id} 应让 1Password 忽略`);
      assert.match(tag, /data-bwignore/, `${id} 应让 Bitwarden 忽略`);
    }
    assert.doesNotMatch(html, /undefined/, 'render() 不得残留 undefined 属性');
  }

  // 2. 保存新 Key：成功提示回显落盘 Key 的掩码，且不含明文
  {
    const { S, els, getPosted } = makeContext({
      overrides: { s_apikey: { value: 'sk-new-key-4242' } }, loadMask: 'sk-n****4242',
    });
    await S.save();
    const [req] = getPosted();
    assert.equal(req.url, '/api/settings');
    assert.equal(req.body['llm.api_key'], 'sk-new-key-4242');
    assert.match(els.get('settingsMsg').innerHTML, /已保存：llm\.api_key；API Key 现为 sk-n\*\*\*\*4242/);
    assert.doesNotMatch(els.get('settingsMsg').innerHTML, /sk-new-key-4242/, '提示不得出现明文 Key');
  }

  // 2b. 没提交 Key 的保存不提 Key，避免每次保存都出现无关提示
  {
    const { S, els, getPosted } = makeContext({
      overrides: { s_sched_enable: { checked: true } }, loadMask: 'sk-o****798d',
    });
    await S.save();
    assert.deepEqual(Object.keys(getPosted()[0].body), ['web.enable_scheduler']);
    assert.doesNotMatch(els.get('settingsMsg').innerHTML, /API Key 现为/);
  }

  // 3. 测试连接成功：说明用的是输入框里的 Key 还是已保存的 Key
  {
    const { S, els } = makeContext({
      post: async () => ({ ok: true, latency_ms: 12, reply: '正常',
        api_key_masked: 'sk-n****4242', api_key_source: 'saved' }),
    });
    await S.testLLM();
    assert.match(els.get('llmTestMsg').innerHTML,
      /✓ 连接正常 · 12ms · Key sk-n\*\*\*\*4242（已保存） · 模型回复「正常」/);
  }
  {
    const { S, els } = makeContext({
      post: async () => ({ ok: true, latency_ms: 3, reply: '<b>',
        api_key_masked: 'sk-n****4242', api_key_source: 'form' }),
    });
    await S.testLLM();
    assert.match(els.get('llmTestMsg').innerHTML, /Key sk-n\*\*\*\*4242（输入框）/);
    assert.doesNotMatch(els.get('llmTestMsg').innerHTML, /<b>/, '模型回复仍需转义');
  }

  // 3b. 服务端未回传掩码：提示退回原文，不残留 "undefined"
  {
    const { S, els } = makeContext({ post: async () => ({ ok: true, latency_ms: 3, reply: '正常' }) });
    await S.testLLM();
    assert.match(els.get('llmTestMsg').innerHTML, /✓ 连接正常 · 3ms · 模型回复「正常」/);
  }

  // 4. 失焦触发的自动探测先发出、后返回：不得覆盖用户紧接着点的「测试连接」结果
  for (const probeResult of [
    { ok: true, models: ['a'], count: 1 },
    { ok: false, error: '认证失败：输入框里的 Key sk-o****798d 被接口拒绝' },
  ]) {
    const pending = {};
    const { S, els } = makeContext({
      post: (url) => new Promise((resolve) => { pending[url] = resolve; }),
    });
    const probe = S.fetchModels(true);
    const test = S.testLLM();
    pending['/api/llm/test']({ ok: true, latency_ms: 5, reply: '正常',
      api_key_masked: 'sk-n****4242', api_key_source: 'form' });
    await test;
    pending['/api/llm/models'](probeResult);
    await probe;
    assert.match(els.get('llmTestMsg').innerHTML,
      /✓ 连接正常 · 5ms · Key sk-n\*\*\*\*4242（输入框）/, `探测结果不得覆盖测试结果：${JSON.stringify(probeResult)}`);
  }

  console.log('settings key feedback UI check passed');
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
