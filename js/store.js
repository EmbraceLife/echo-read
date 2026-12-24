/* ------------------------------------------------------------------
   store.js —— 注释 / 设置 / 播放位置 的本地存储
   注释结构：
   { v:1, updatedAt, entries:{ "w:perfectly": {...}, "p:thank you very much": {...} } }
   ------------------------------------------------------------------ */
const HPStore = (function () {

  /* 只有本地 serve.py 才做磁盘镜像；GitHub Pages 这类纯静态托管没有写入口 */
  const LOCAL_SERVER = /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(location.host);

  const K_NOTES = 'hp-notes-v1:';   // 后面拼当前书 / 课的 id，各套内容的注释互不串
  const K_BACKUP = 'hp-notes-backup-v1';
  const K_SET = 'hp-settings-v1';
  const K_POS = 'hp-pos-v1:';

  const DEFAULTS = { lead: 0.5, win: 4, font: 1, dark: false, rate: 0.9, rates: [0.75, 0.9, 1, 1.15] };

  /* 当前正在看哪一套内容（bookId 形如 hp/book1）；注释、进度都按它分桶 */
  let bookId = '';
  let notesPath = 'data/notes.json';

  let notes = null;
  let saveTimer = null;
  let syncing = false;         // 正在发镜像
  let pendingPush = null;      // 发的时候内容又改了，补发一次
  let suppressMirror = false;  // 从磁盘读回时不反向写回去
  let syncState = 'idle';      // idle / sending / saved / failed
  let lastSyncAt = 0;
  let lastSyncCount = null;

  function nowISO() { return new Date().toISOString(); }

  function notesKey() { return K_NOTES + bookId; }

  function loadNotes() {
    try {
      const raw = localStorage.getItem(notesKey());
      if (!raw) return { v: 1, updatedAt: nowISO(), entries: {} };
      const d = JSON.parse(raw);
      if (!d || !d.entries) throw new Error('bad');
      return d;
    } catch (e) {
      return { v: 1, updatedAt: nowISO(), entries: {} };
    }
  }

  function get() {
    if (!notes) notes = loadNotes();
    return notes;
  }

  /* 只写浏览器（从磁盘读回时用，避免又弹回服务器） */
  function writeLocalOnly() {
    notes.updatedAt = nowISO();
    try { localStorage.setItem(notesKey(), JSON.stringify(notes)); } catch (e) { console.warn(e); }
    saveTimer = null;
  }

  function persist(immediate) {
    const write = function () {
      writeLocalOnly();
      if (!suppressMirror) pushMirror(false);
    };
    if (immediate) { if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; } write(); return; }
    if (saveTimer) return;
    saveTimer = setTimeout(write, 300);   // 防抖：不要每敲一个字就落盘
  }

  /* ---------------- 镜像到磁盘：POST /api/notes?book= → data/<来源>/<书>/notes.json ----------------
     浏览器仍是主存（快、离线也能用），磁盘那份只是副本，给备份 / git / 换浏览器用。 */
  function docText() {
    const d = get();
    return JSON.stringify({ v: d.v, updatedAt: d.updatedAt, entries: d.entries });
  }

  function pushMirror(beacon) {
    if (suppressMirror) return;
    if (!LOCAL_SERVER) { syncState = 'local'; return; }
    const text = docText();

    const url = '/api/notes?book=' + encodeURIComponent(bookId);
    if (beacon && navigator.sendBeacon) {
      // 关页面 / 切后台时 fetch 可能来不及发完，交给浏览器保证送达
      try {
        navigator.sendBeacon(url, new Blob([text], { type: 'application/json' }));
        return;
      } catch (e) { /* 退回到普通 fetch */ }
    }

    if (syncing) { pendingPush = text; return; }   // 一次只发一个，不排长队
    syncing = true;
    syncState = 'sending';
    fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: text
    })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (res) {
        syncState = 'saved';
        lastSyncAt = Date.now();
        lastSyncCount = (res && res.entries) != null ? res.entries : null;
      })
      .catch(function (e) {
        syncState = 'failed';
        console.warn('注释没镜像进这套内容的 notes.json（本地服务开着吗？）', e);
      })
      .then(function () {
        syncing = false;
        if (pendingPush) {
          const again = pendingPush;
          pendingPush = null;
          pushMirror(false);   // 期间又改过，补发一次最新内容
        }
      });
  }

  /* ---------------- 启动时读回磁盘那份（文件更新就用文件） ---------------- */
  function hydrate(cb) {
    if (!LOCAL_SERVER) { if (cb) cb(); return; }
    fetch(notesPath + '?ts=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (doc) {
        if (!doc || !doc.entries || !Object.keys(doc.entries).length) { if (cb) cb(); return; }
        const local = get();
        const localEmpty = !Object.keys(local.entries).length;
        const localT = local.updatedAt ? new Date(local.updatedAt).getTime() : 0;
        const fileT = doc.updatedAt ? new Date(doc.updatedAt).getTime() : 0;
        // 浏览器里空的，或者文件更新（换浏览器 / 清过缓存）→ 以文件为准
        if (localEmpty || fileT > localT) {
          try { localStorage.setItem(K_BACKUP, localStorage.getItem(notesKey()) || ''); } catch (e) {}
          notes = { v: doc.v || 1, updatedAt: doc.updatedAt || nowISO(), entries: doc.entries };
          suppressMirror = true;
          writeLocalOnly();
          suppressMirror = false;
        }
        if (cb) cb();
      })
      .catch(function (e) {
        if (e) console.warn('这套内容的 notes.json 没读到，用浏览器里那份', e);
        if (cb) cb();
      });
  }

  function getEntry(key) {
    return get().entries[key] || null;
  }

  function has(key) {
    return !!get().entries[key];
  }

  function entryMap() {
    const m = new Map();
    Object.keys(get().entries).forEach(function (k) { m.set(k, get().entries[k]); });
    return m;
  }

  /* 创建或更新一条 */
  function upsert(key, patch) {
    const d = get();
    const cur = d.entries[key] || {
      type: key.slice(0, 1) === 'p' ? 'phrase' : (key.slice(0, 1) === 'q' ? 'qa' : 'word'),
      key: key.replace(/^[wpq]:/, ''),
      display: patch.display || key.replace(/^[wp]:/, ''),
      note: '',
      kind: '生词',
      tags: [],                 // 附加标签（幽默 / 启发……），跟主类 kind 共存
      createdAt: Date.now(),
      updatedAt: Date.now()
    };
    Object.assign(cur, patch || {}, { updatedAt: Date.now() });
    if (!cur.display) cur.display = cur.key;
    if (!Array.isArray(cur.tags)) cur.tags = [];   // 老数据没有 tags，读的时候补齐
    d.entries[key] = cur;
    persist();
    return cur;
  }

  /* 附加标签：点一下加上，再点一下去掉 */
  function toggleTag(key, tag, display) {
    const cur = getEntry(key);
    if (!cur && !display) return null;
    const tags = ((cur && cur.tags) || []).slice();
    const at = tags.indexOf(tag);
    if (at >= 0) tags.splice(at, 1); else tags.push(tag);
    upsert(key, { tags: tags, display: display || (cur && cur.display) });
    return tags;
  }

  /* 旧 key 搬家：校正表把拼错的词改对之后，之前写在错词上的注释不要丢 */
  function aliasKey(from, to, display) {
    const d = get();
    const cur = d.entries[from];
    if (!cur || d.entries[to]) return false;
    d.entries[to] = Object.assign({}, cur, {
      key: to.replace(/^[wp]:/, ''),
      display: display || cur.display,
      aliasedFrom: from,
      updatedAt: Date.now()
    });
    delete d.entries[from];
    persist(true);
    return true;
  }

  function remove(key) {
    const d = get();
    if (!d.entries[key]) return false;
    delete d.entries[key];
    persist(true);
    return true;
  }

  function setNote(key, note, display) {
    if (!note || !note.trim()) {
      // 空了但留着条目 → 变成“待补”
      const cur = getEntry(key);
      if (cur) { upsert(key, { note: '', kind: '待补' }); return; }
      upsert(key, { note: '', kind: '待补', display: display });
      return;
    }
    upsert(key, { note: note.trim(), display: display });
  }

  function count() { return Object.keys(get().entries).length; }

  function list() {
    return Object.keys(get().entries)
      .map(function (k) { return Object.assign({ _key: k }, get().entries[k]); })
      .sort(function (a, b) { return (b.updatedAt || 0) - (a.updatedAt || 0); });
  }

  function maxPhraseLen() {
    let n = 2;
    Object.keys(get().entries).forEach(function (k) {
      if (k.slice(0, 2) === 'p:') {
        n = Math.max(n, k.slice(2).split(' ').length);
      }
    });
    return n;
  }

  /* ---------------- 导入导出 ---------------- */
  function exportBlob() {
    const d = get();
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const payload = JSON.stringify({ v: d.v, updatedAt: d.updatedAt, entries: d.entries }, null, 2);
    return { filename: 'hp-notes-' + stamp + '.json', text: payload };
  }

  /* 合并：逐条比 updatedAt，新的赢；返回统计 */
  function importText(text) {
    const incoming = JSON.parse(text);
    if (!incoming || typeof incoming !== 'object' || !incoming.entries) {
      throw new Error('文件格式不对，缺少 entries 字段');
    }
    try { localStorage.setItem(K_BACKUP, localStorage.getItem(notesKey()) || ''); } catch (e) {}

    const d = get();
    let added = 0, updated = 0, skipped = 0;

    Object.keys(incoming.entries).forEach(function (k) {
      const inc = incoming.entries[k];
      if (!inc) return;
      const cur = d.entries[k];
      if (!cur) { d.entries[k] = inc; added++; return; }
      const a = cur.updatedAt || 0, b = inc.updatedAt || 0;
      if (b > a) { d.entries[k] = inc; updated++; }
      else { skipped++; }
    });

    persist(true);
    return { added: added, updated: updated, skipped: skipped };
  }

  function clearAll() {
    try { localStorage.setItem(K_BACKUP, localStorage.getItem(notesKey()) || ''); } catch (e) {}
    notes = { v: 1, updatedAt: nowISO(), entries: {} };
    persist(true);
  }

  /* ---------------- 设置 ---------------- */
  function settings() {
    try {
      const raw = localStorage.getItem(K_SET);
      return Object.assign({}, DEFAULTS, raw ? JSON.parse(raw) : {});
    } catch (e) { return Object.assign({}, DEFAULTS); }
  }
  function saveSettings(s) {
    try { localStorage.setItem(K_SET, JSON.stringify(s)); } catch (e) {}
  }

  /* ---------------- 切换到另一套内容：注释缓存、磁盘路径、分桶键一起换 ---------------- */
  function setContext(id, np) {
    bookId = id || '';
    notesPath = np || 'data/notes.json';
    notes = null;                 // 强制下一次读本地这本的注释
  }

  /* ---------------- 播放位置 ---------------- */
  function positions() {
    try { return JSON.parse(localStorage.getItem(K_POS + bookId) || '{}'); } catch (e) { return {}; }
  }
  function savePositions(p) {
    try { localStorage.setItem(K_POS + bookId, JSON.stringify(p)); } catch (e) {}
  }
  function getPos(ch) { return positions()[ch] || null; }
  function setPos(ch, t) {
    const p = positions();
    p[ch] = Math.round(t * 10) / 10;
    savePositions(p);
  }

  /* 防抖窗口里用户关页面、切后台，可能丢最后几个字 —— 这里补一刀 */
  function flushNow() {
    if (!notes) return;
    if (!saveTimer) return;              // 没有待写的字，就不用惊动磁盘
    clearTimeout(saveTimer);
    saveTimer = null;
    writeLocalOnly();
    pushMirror(true);
  }
  window.addEventListener('pagehide', flushNow);
  window.addEventListener('beforeunload', flushNow);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') flushNow();
  });

  return {
    get: get, getEntry: getEntry, has: has, entryMap: entryMap,
    upsert: upsert, remove: remove, setNote: setNote, toggleTag: toggleTag, aliasKey: aliasKey,
    count: count, list: list, maxPhraseLen: maxPhraseLen,
    exportBlob: exportBlob, importText: importText, clearAll: clearAll,
    settings: settings, saveSettings: saveSettings,
    getPos: getPos, setPos: setPos,
    setContext: setContext,
    hydrate: hydrate, pushMirror: pushMirror,
    syncInfo: function () { return { state: syncState, at: lastSyncAt, count: lastSyncCount }; },
    flush: function () { if (notes) persist(true); }
  };
})();
