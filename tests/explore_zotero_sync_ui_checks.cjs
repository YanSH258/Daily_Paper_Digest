// Zotero 桌面同步状态条的前端状态转换与防重复检查
// 运行：node tests/explore_zotero_sync_ui_checks.cjs
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const src = fs.readFileSync(path.join(__dirname, '../src/static/js/explorer.js'), 'utf8');

function extractFn(name) {
  const start = src.indexOf(`function ${name}(`);
  const asyncStart = src.indexOf(`async function ${name}(`);
  const idx = asyncStart !== -1 && (start === -1 || asyncStart < start) ? asyncStart : start;
  assert.ok(idx !== -1, `missing ${name}`);
  let depth = 0;
  let started = false;
  for (let i = idx; i < src.length; i++) {
    if (src[i] === '{') {
      depth++;
      started = true;
    } else if (src[i] === '}') {
      depth--;
      if (started && depth === 0) return src.slice(idx, i + 1);
    }
  }
  throw new Error(`unterminated ${name}`);
}

const helpers = [
  'stopSyncPoll',
  'syncLink',
  'renderSyncStatus',
  'runSyncCheck',
  'beginSyncTracking',
  'recheckSync',
].map(extractFn).join('\n');

function createHarness(postImpl) {
  const bar = { hidden: true, innerHTML: '', dataset: {} };
  const timers = [];
  let nowMs = 1000;
  const ctx = {
    id: 4,
    data: { version: 3 },
    root: { hidden: false },
    syncState: null,
    syncTimer: null,
    syncSeq: 0,
    SYNC_POLL_MS: 1500,
    SYNC_TIMEOUT_MS: 4500,
    $: (k) => (k === 'syncBar' ? bar : null),
    esc: (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
    btn: (a, t, v = '') => `<button data-action="${a}" data-value="${v}">${t}</button>`,
    post: postImpl,
    setTimeout: (fn, ms) => {
      const entry = { id: timers.length + 1, fn, ms, cleared: false };
      timers.push(entry);
      return entry.id;
    },
    clearTimeout: (tid) => {
      const entry = timers.find((t) => t.id === tid);
      if (entry) entry.cleared = true;
    },
    Date: { now: () => nowMs },
  };
  vm.createContext(ctx);
  vm.runInContext(
    `${helpers}
    globalThis.__api = { beginSyncTracking, recheckSync, renderSyncStatus, stopSyncPoll, getState: () => syncState };`,
    ctx
  );
  return {
    api: ctx.__api,
    bar,
    advance: async (ms) => {
      nowMs += ms;
      const pending = timers.filter((t) => !t.cleared);
      timers.length = 0;
      for (const t of pending) {
        t.fn();
      }
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
    },
  };
}

(async () => {
  const target = {
    collection_key: 'NEWC0001',
    collection_name: '子分类<测试>',
    collection_parent: 'COLL0001',
    collection_created: true,
    item_keys: ['ITEM0001'],
    filed_item_keys: ['ITEM0001'],
  };

  // 1. 延迟后同步完成：云端已保存 + 等待同步 -> 桌面已同步 + zotero:// 链接 + 转义分类名
  let calls = [];
  let pollReplies = [
    { status: 'pending', cloud_saved: true, message: '等待同步中…', hint: '可手动点击同步' },
    { status: 'synced', cloud_saved: true, message: '桌面端已同步', hint: '' },
  ];
  let h = createHarness(async (action, body) => {
    calls.push({ action, body });
    return pollReplies.shift();
  });
  h.api.beginSyncTracking({
    message: '新增入库 1 篇。Zotero 新增 1 篇，已存在 0 篇',
    zotero_target: target,
    zotero_sync: { status: 'pending', cloud_saved: true, message: '云端已保存，正在等待同步…', hint: '无需重启' },
  });
  assert.equal(h.bar.hidden, false);
  assert.equal(h.bar.dataset.status, 'pending');
  assert.match(h.bar.innerHTML, /云端已保存/);
  assert.match(h.bar.innerHTML, /等待同步/);
  assert.match(h.bar.innerHTML, /子分类&lt;测试&gt;/);
  assert.ok(!h.bar.innerHTML.includes('zotero://'));

  await h.advance(1500);
  assert.equal(h.bar.dataset.status, 'pending');
  await h.advance(1500);
  assert.equal(h.bar.dataset.status, 'synced');
  assert.match(h.bar.innerHTML, /桌面已同步/);
  assert.match(h.bar.innerHTML, /zotero:\/\/select\/library\/collections\/NEWC0001\/items\/ITEM0001/);
  assert.deepEqual(calls.map((c) => c.action), ['zoteroSyncStatus', 'zoteroSyncStatus']);

  // 2. 超时后展示手动同步提示，点击重新检测只调用只读 zoteroSyncStatus，不重复写入
  calls = [];
  let mode = 'pending';
  h = createHarness(async (action, body) => {
    calls.push({ action, body });
    if (mode === 'pending') {
      return { status: 'pending', cloud_saved: true, message: '尚未出现', hint: '请点击同步' };
    }
    return { status: 'synced', cloud_saved: true, message: '已同步', hint: '' };
  });
  h.api.beginSyncTracking({
    message: 'Zotero 新增 1 篇',
    zotero_target: target,
    zotero_sync: { status: 'pending', cloud_saved: true, message: '等待同步', hint: '' },
  });
  await h.advance(1500);
  await h.advance(1500);
  await h.advance(1500);
  assert.equal(h.bar.dataset.status, 'timeout');
  assert.match(h.bar.innerHTML, /云端已保存/);
  assert.match(h.bar.innerHTML, /同步超时/);
  assert.match(h.bar.innerHTML, /无需重复导入/);
  assert.match(h.bar.innerHTML, /data-action="recheckSync"/);

  mode = 'synced';
  await h.api.recheckSync();
  assert.equal(h.bar.dataset.status, 'synced');
  assert.ok(calls.every((c) => c.action === 'zoteroSyncStatus'));

  // 3. 桌面端不可用时不误报云端失败
  h = createHarness(async () => ({ status: 'unavailable', cloud_saved: true, message: '未运行' }));
  h.api.beginSyncTracking({
    message: 'Zotero 新增 1 篇',
    zotero_target: target,
    zotero_sync: { status: 'unavailable', cloud_saved: true, message: '无法连接本机 Zotero 桌面端', hint: '云端记录已安全保存' },
  });
  assert.equal(h.bar.dataset.status, 'unavailable');
  assert.match(h.bar.innerHTML, /云端已保存/);
  assert.match(h.bar.innerHTML, /桌面端不可用/);
  assert.match(h.bar.innerHTML, /data-action="recheckSync"/);

  console.log('explore_zotero_sync_ui_checks: PASS');
})();
