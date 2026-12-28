/* ==================== 卡片复习（Anki 式）====================
   原料就是复习台里的笔记：notes 里每条笔记都有固定骨架
   （**什么意思** / **情感色彩** / **这里的用法** / 适合用 / 别用 + > 原句），
   所以不用 AI，按小标题切就能稳定拆卡。

   两种卡（P0）：
     def   —— 正面只有词；背面「什么意思 + 情感色彩」
     cloze —— 正面把原句挖空；背面「词 + 这句里怎么用」

   排程：FSRS-6（见 js/fsrs.js），21 个参数用官方默认，目标留存 0.9，
   单步学习 10 分钟，不开 fuzz。四档打分 忘记 / 有点难 / 还行 / 很熟 = 1/2/3/4
   （对应 Anki 的 Again / Hard / Good / Easy）。
   旧卡（老的 SM-2 阶梯）第一次评分时按 fromLegacy 迁过来：S=旧间隔天数，
   D=clamp(15-4*旧ease)，到期日设为当天。
   每天新卡上限 10 张，同一个词一天只放一张卡。
   进度存 localStorage（hp-srs-v1），可整包导出 json。

   复习记录（revlog）：每评一次分，就往 ST.rev 追加一行，字段照 Anki
   的 revlog 表来（id/cid/ease/ivl/lastIvl/time/type），其中 ease 在
   FSRS 时代存的是 1–4 的评分。这样以后要自己算 FSRS、要用
   fsrs-optimizer 训练参数、或者同步进真 Anki，都不用返工。 */
(function () {
  'use strict';

  let bookId = '';
  const KEY_PREFIX = 'hp-srs-v1:';
  const NEW_PER_DAY = 10;
  const DAY = 86400000;
  /* revlog 列顺序（照 Anki）：at=复习时刻ms, cid=卡片id, rating=评分1–4,
     ivlAfter=这次排的天数, ivlBefore=评分前的天数, elapsedMs=看了多久,
     type=0 学新卡 / 1 重学 / 2 复习（Anki 还有 3 提前练、4 手动重排，我们不用） */
  const REV_COLS = ['at', 'cid', 'rating', 'ivlAfter', 'ivlBefore', 'elapsedMs', 'type'];
  const REV_MAX = 50000;        // 兜底，超了就丢最老的，别把 localStorage 塞爆
  const CAP_MS = 60000;         // 对齐 Anki 的 cap_answer_time_to_secs=60
  const GRADES = [
    { id: 0, label: '忘记', cls: 'g0', tip: '完全想不起来（10 分钟后再来）' },
    { id: 1, label: '有点难', cls: 'g1', tip: '想了很久才对（间隔减半）' },
    { id: 2, label: '还行', cls: 'g2', tip: '正常想起来了' },
    { id: 3, label: '很熟', cls: 'g3', tip: '秒答（间隔跳一档）' },
  ];

  /* ---------- 进度存档 ---------- */
  function today() {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function key() { return KEY_PREFIX + bookId; }

  function loadState() {
    let st = null;
    try { st = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (e) { st = null; }
    if (!st || !st.cards) st = { v: 1, cards: {}, day: { date: today(), newN: 0 }, rev: [] };
    if (!st.day || st.day.date !== today()) st.day = { date: today(), newN: 0 };
    if (!Array.isArray(st.rev)) st.rev = [];          // 老存档没有 revlog：补一个空表，不迁移
    st.revcols = REV_COLS;                            // 列顺序以代码为准，旧文件也补上
    return st;
  }

  let ST = loadState();

  const LOCAL = /^(localhost|127\.0\.0\.1)(:|$)/.test(location.host);
  let mirrorTimer = null;

  function saveLocal() {
    try { localStorage.setItem(key(), JSON.stringify(ST)); } catch (e) {}
  }

  /* 本地跑的时候，进度同时写进这本书自己的 srs.json：浏览器清缓存也不会丢 */
  function saveState() {
    saveLocal();
    if (!LOCAL) return;
    clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(function () {
      fetch('/api/srs?book=' + encodeURIComponent(bookId), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(ST),
      }).catch(function () {});
    }, 400);
  }

  function hydrate() {
    if (!LOCAL || !bookId) return;
    fetch('/api/srs?book=' + encodeURIComponent(bookId), { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.cards) return;
        let changed = false;
        Object.keys(d.cards).forEach(function (k) {
          const disk = d.cards[k];
          const mine = ST.cards[k];
          // 两边都有：谁的复习次数多就听谁的（谁也不会把对方的进度吃掉）
          if (!mine || (disk.reps || 0) > (mine.reps || 0)) { ST.cards[k] = disk; changed = true; }
        });
        if (d.day && d.day.date === today() && d.day.newN > (ST.day.newN || 0)) {
          ST.day.newN = d.day.newN; changed = true;
        }
        // revlog 两边取并集（at+cid 去重并按时间排序）：磁盘那份是全量，本地只补它没有的
        const diskRev = Array.isArray(d.rev) ? d.rev : [];
        if (diskRev.length) {
          const mine = Array.isArray(ST.rev) ? ST.rev : [];
          const seen = {};
          const all = [];
          mine.concat(diskRev).forEach(function (r) {
            if (!Array.isArray(r) || !r.length) return;
            const k = r[1] + '@' + r[0];
            if (seen[k]) return;
            seen[k] = 1; all.push(r);
          });
          all.sort(function (a, b) { return a[0] - b[0]; });
          if (all.length !== mine.length) changed = true;
          ST.rev = all.slice(-REV_MAX);
        }
        if (changed) { saveLocal(); if (typeof syncChip === 'function') syncChip(); }
      })
      .catch(function () {});
  }

  /* ---------- 把笔记切成卡 ---------- */
  const BULLET = /^\s*[-*]\s*\*\*(.+?)\*\*\s*[：:]\s*(.+)$/;

  function parseNote(md) {
    const out = { bullets: {}, quote: '', heads: [] };
    (md || '').split('\n').forEach(function (raw) {
      const line = raw.trim();
      const m = line.match(BULLET);
      if (m) {
        const label = m[1].trim();
        if (!out.bullets[label]) out.bullets[label] = m[2].trim();
        return;
      }
      if (!out.quote && /^>\s*/.test(line)) out.quote = line.replace(/^>\s*/, '').replace(/\*\*/g, '');
    });
    return out;
  }

  function pick(o, names) {
    for (let i = 0; i < names.length; i++) if (o.bullets[names[i]]) return o.bullets[names[i]];
    return '';
  }

  function escapeRe(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

  function clozeOf(quote, word) {
    if (!quote || !word) return '';
    // 词里可能有空格（phrase），按整串匹配；大小写不敏感
    const re = new RegExp('(^|[^A-Za-z])(' + escapeRe(word) + ')([^A-Za-z]|$)', 'i');
    const m = quote.match(re);
    if (!m) return '';
    return quote.replace(re, function (_, a, w, b) { return a + '＿＿＿' + b; });
  }

  function buildPool() {
    const pool = [];
    const entries = (typeof HPStore !== 'undefined' && HPStore.list ? HPStore.list() : []) || [];
    entries.forEach(function (en) {
      const note = parseNote(en.note || '');
      const def = pick(note, ['什么意思', '释义', '词义']);
      const feel = pick(note, ['情感色彩', '情感', '语气']);
      const usage = pick(note, ['这里的用法', '这里是什么用法', '用法']);
      const word = (en.display || en.key || '').trim();
      if (!word) return;
      const at = en.at || {};
      const ch = at.ch || 1, si = at.si != null ? at.si : -1;
      const kindLabel = (en.kind && en.kind !== '待补') ? en.kind : (en.type === 'phrase' ? '表达' : '生词');
      const tag = kindLabel + ' · 第 ' + ch + ' 章';
      const base = { key: en.key, word: word, tag: tag, ch: ch, si: si };
      const quote = note.quote;

      if (def) pool.push(Object.assign({}, base, {
        id: en.key + '#def', kind: 'def', front: word,
        back: [
          { h: '什么意思', t: def },
          feel ? { h: '情感色彩', t: feel } : null,
          (usage && en.type === 'phrase') ? { h: '这里的用法', t: usage } : null,
        ].filter(Boolean),
      }));

      const clz = clozeOf(quote, word);
      if (clz) pool.push(Object.assign({}, base, {
        id: en.key + '#cloze', kind: 'cloze', front: clz,
        back: [
          { h: '答案', t: word },
          usage ? { h: '这句里怎么用', t: usage } : (def ? { h: '什么意思', t: def } : null),
        ].filter(Boolean),
        quote: quote,
      }));

      /* 问答卡：跨多句的一问一答。正面是问题一句话，背面在渲染时取区间原文 */
      if (en.type === 'qa') {
        const end = (at.siEnd != null) ? at.siEnd : si;
        pool.push(Object.assign({}, base, {
          id: en.key + '#qa', kind: 'qa', front: word,
          siEnd: end, back: [],
        }));
      }
    });
    /* 「本章问答」里的每一张问答卡也自动进复习队列：问题 = 正面，回答 + 展开 = 背面。
       自动分节的目录条目（kind=toc）只当目录，不算卡片。 */
    const qas = (window.HPQa && typeof window.HPQa.cardItems === 'function') ? window.HPQa.cardItems() : [];
    (qas || []).forEach(function (it) {
      const q = String(it.q || it.title || '').trim();
      if (!q) return;
      const ch = Number(it.ch) || 1;
      const si = Number(it.si);
      const siEnd = (it.siEnd != null) ? Number(it.siEnd) : si;
      const qid = 'qa:' + ch + ':' + String(it.id || '');
      const back = [];
      if (it.a) back.push({ h: '回答', t: it.a });
      if (it.explain) back.push({ h: '展开', t: it.explain });
      pool.push({
        key: qid,
        id: qid + '#qa',
        kind: 'qa',
        word: q,
        front: q,
        tag: '问答 · 第 ' + ch + ' 章',
        ch: ch,
        si: isFinite(si) ? si : -1,
        siEnd: isFinite(siEnd) ? siEnd : si,
        back: back,
      });
    });
    return pool;
  }

  /* ---------- 排程 ---------- */
  /* 写一行 revlog。评分 g 是 0–3，存进去转成 Anki 的 1–4。 */
  function logRev(cid, g, ivlBefore, ivlAfter, elapsedMs, type, at) {
    if (!Array.isArray(ST.rev)) ST.rev = [];
    const ms = Math.min(CAP_MS, Math.max(0, Math.round(elapsedMs || 0)));
    ST.rev.push([at || Date.now(), cid, g + 1, ivlAfter, ivlBefore, ms, type]);
    if (ST.rev.length > REV_MAX) ST.rev = ST.rev.slice(ST.rev.length - REV_MAX);
  }

  function stOf(card) {
    let c = ST.cards[card.id];
    if (!c) { c = ST.cards[card.id] = FSRS.newCard(); return c; }
    if (!c.state) { c = ST.cards[card.id] = FSRS.fromLegacy(c); }   // 旧 SM-2 卡迁到 FSRS
    return c;
  }

  function grade(card, g, elapsedMs) {
    const c = stOf(card);
    const now = Date.now();
    const before = { ivl: c.ivl, reps: c.reps, state: c.state };
    const next = FSRS.review(c, g + 1, now);          // g 是 0–3，FSRS 要 1–4
    Object.keys(next).forEach(function (k) { c[k] = next[k]; });
    /* revlog 的 type 照 Anki：这张卡这次是从哪个阶段答的
       0 学新卡 / 1 重学 / 2 复习 */
    const type = before.state === 'review' ? 2 : (before.state === 'relearn' ? 1 : 0);
    logRev(card.id, g, before.ivl, c.ivl, elapsedMs, type, now);
    saveState();
  }

  function dueReview(pool) {
    const now = Date.now();
    return pool.filter(function (c) {
      const s = ST.cards[c.id];
      return s && s.reps > 0 && s.due <= now;
    });
  }

  function newQueue(pool) {
    const left = Math.max(0, NEW_PER_DAY - ST.day.newN);
    if (!left) return [];
    const out = [];
    const seenKey = {};
    pool.forEach(function (c) {
      if (out.length >= left) return;
      const s = ST.cards[c.id];
      if (s && s.reps > 0) return;
      if (seenKey[c.key]) return;             // 同一个词一天只放一张卡
      seenKey[c.key] = 1;
      out.push(c);
    });
    return out;
  }

  /* 今天的卡（到期复习 + 今天的新卡），给「朗读复习」用。
     只读不写：不占每日新卡额度，也不改任何进度。 */
  function todayCards() {
    const p = buildPool();
    return dueReview(p).concat(newQueue(p)).map(function (c) {
      return { id: c.id, ch: c.ch, si: c.si, siEnd: c.siEnd, word: c.word, kind: c.kind };
    });
  }

  /* 换书 / 换课程：进度按这本书重新分桶，并把磁盘那份接上 */
  function setContext(id) {
    bookId = id || '';
    ST = loadState();
    hydrate();
    refresh();
  }

  /* 问答清单加载/编辑后调用：重算卡池与顶栏待复习数量（不用刷新页面） */
  function refresh() {
    if (open) return;
    pool = buildPool();
    syncChip();
  }

  /* 复习记录只读副本，给统计面板 / 导出用；列名见 REV_COLS */
  function revlog() {
    return { cols: REV_COLS.slice(), rows: (Array.isArray(ST.rev) ? ST.rev : []).slice() };
  }

  window.HPCards = { todayCards: todayCards, setContext: setContext, revlog: revlog, refresh: refresh };

  function counts(pool) {
    const rev = dueReview(pool).length;
    const nw = newQueue(pool).length;
    return { rev: rev, nw: nw, total: rev + nw };
  }

  /* ---------- 界面 ---------- */
  const el = {};
  let pool = [];
  let queue = [];
  let idx = 0;
  let flipped = false;
  let open = false;
  let resumed = false;          // 关过窗口但队列还没走完：点胶囊就是接着做
  let shownAt = 0;              // 这张卡是什么时候亮出来的（算 elapsedMs 用）

  function buildUi() {
    const wrap = document.createElement('div');
    wrap.id = 'cardWrap';
    wrap.className = 'card-wrap hidden';
    wrap.innerHTML =
      '<div class="card-shell" role="dialog" aria-label="卡片复习">' +
        '<div class="card-top">' +
          '<span class="card-count" id="cardCount"></span>' +
          '<button class="card-x" id="cardX" title="退出（Esc）">✕</button>' +
        '</div>' +
        '<div class="card-body" id="cardBody"></div>' +
        '<div class="card-foot">' +
          '<div class="card-hint" id="cardHint">空格 翻面 · 1–4 打分 · Esc 退出</div>' +
          '<div class="card-acts" id="cardActs"></div>' +
          '<div class="card-grades hidden" id="cardGrades"></div>' +
        '</div>' +
      '</div>';
    document.body.appendChild(wrap);
    el.wrap = wrap;
    el.body = wrap.querySelector('#cardBody');
    el.count = wrap.querySelector('#cardCount');
    el.hint = wrap.querySelector('#cardHint');
    el.acts = wrap.querySelector('#cardActs');
    el.grades = wrap.querySelector('#cardGrades');

    el.grades.innerHTML = GRADES.map(function (g) {
      return '<button class="cg ' + g.cls + '" data-g="' + g.id + '" title="' + g.tip + '">' +
        '<b>' + (g.id + 1) + '</b>' + g.label + '</button>';
    }).join('');

    wrap.querySelector('#cardX').addEventListener('click', close);
    el.grades.addEventListener('click', function (e) {
      const b = e.target.closest('[data-g]');
      if (b) gradeCurrent(Number(b.dataset.g));
    });

    // 顶栏胶囊
    const chip = document.createElement('button');
    chip.id = 'cardBtn';
    chip.className = 'chip card-chip';
    chip.innerHTML = '待复习 <b id="cardN">0</b>';
    const left = document.querySelector('.top-left');
    if (left) left.appendChild(chip);
    el.chip = chip;
    chip.addEventListener('click', start);

    // 朗读复习：不看卡片，直接把今天每张卡对应的句子（带上句、下句）读出来
    const lchip = document.createElement('button');
    lchip.id = 'listenBtn';
    lchip.className = 'chip card-chip';
    lchip.textContent = '🔊 朗读复习';
    lchip.title = '不听讲解、只磨耳朵：把今天每张卡的那句话连同上句、下句播一遍';
    if (left) left.appendChild(lchip);
    el.listen = lchip;
    lchip.addEventListener('click', function () {
      if (typeof window.__hpListen !== 'function') return;
      const list = todayCards();
      if (!list.length) { window.__hpListen([]); return; }
      window.__hpListen(list);
    });

    // 卡片模式下把按键接管过来，别让正文的快捷键插手
    window.addEventListener('keydown', onKey, true);
  }

  function syncChip() {
    if (!el.chip) return;
    const n = counts(pool);
    const left = Math.max(0, queue.length - idx);
    if (resumed && left > 0) {
      el.chip.innerHTML = '继续复习 <b id="cardN">' + left + '</b>';
      el.chip.title = '刚才那轮还剩 ' + left + ' 张（点击接着做）';
      el.chip.classList.remove('zero');
      return;
    }
    el.chip.innerHTML = '待复习 <b id="cardN">' + n.total + '</b>';
    el.chip.title = '新卡 ' + n.nw + ' · 复习 ' + n.rev + '（点击开始）';
    el.chip.classList.toggle('zero', n.total === 0);
  }

  function render() {
    const c = queue[idx];
    if (!c) return finish();
    const s = stOf(c);
    flipped = false;
    shownAt = Date.now();
    el.grades.classList.add('hidden');
    el.acts.classList.add('hidden');
    el.count.textContent = '新 ' + Math.max(0, NEW_PER_DAY - ST.day.newN) + ' · 复习 ' + dueReview(pool).length +
      ' · 本轮 ' + (idx + 1) + '/' + queue.length;
    el.body.className = 'card-body';
    el.body.innerHTML =
      '<div class="card-tag">' + c.tag + '</div>' +
      '<div class="card-front">' + HPMd.esc(c.front) + '</div>' +
      '<div class="card-back hidden" id="cardBack"></div>';
    el.hint.textContent = '空格 翻面 · 1–4 打分 · Esc 退出';
    const back = el.body.querySelector('#cardBack');
    let backRows = c.back;
    if (c.kind === 'qa' && !(Array.isArray(c.back) && c.back.length)) {
      const txt = (typeof window.__hpCardSegText === 'function')
        ? window.__hpCardSegText(c.ch, c.si, c.siEnd) : '';
      backRows = [{ h: '回答', t: txt || '（区间原文还没读到，回原文听一遍）' }];
    }
    back.innerHTML = backRows.map(function (b) {
      return '<div class="cb-row"><span class="cb-h">' + HPMd.esc(b.h) + '</span>' +
        '<div class="cb-t">' + HPMd.toHtml(b.t) + '</div></div>';
    }).join('');
    c.quote ? back.insertAdjacentHTML('beforeend', '<div class="cb-quote">' + HPMd.toHtml('> ' + c.quote) + '</div>') : null;
    el.acts.innerHTML = '';
    if (c.si >= 0) {
      ['say', 'jump'].forEach(function (m) {
        const b = document.createElement('button');
        b.className = 'cact';
        b.dataset.mode = m;
        b.textContent = m === 'say' ? (c.kind === 'qa' ? '🔊 朗读回答' : '🔊 朗读这句') : '回到原文';
        b.addEventListener('click', function () { jump(c, m); });
        el.acts.appendChild(b);
      });
    }
  }

  function flip() {
    if (!open || flipped) return;
    flipped = true;
    const back = el.body.querySelector('#cardBack');
    if (back) back.classList.remove('hidden');
    el.body.classList.add('flipped');
    el.grades.classList.remove('hidden');
    el.acts.classList.remove('hidden');
    el.hint.textContent = '想不起来就按 1（忘记）· 想得很顺就按 4（很熟）';
  }

  function jump(c, mode) {
    if (!window.__hpCardJump) return;
    if (mode === 'jump') close();
    window.__hpCardJump(c.ch, c.si, mode, c.siEnd);
  }

  function gradeCurrent(g) {
    const c = queue[idx];
    if (!c || !flipped) return;
    const s = stOf(c);
    if (s.reps === 0) ST.day.newN++;          // 这张算今天的新卡
    grade(c, g, shownAt ? Date.now() - shownAt : 0);
    idx++;
    syncChip();
    render();
  }

  function start() {
    // 上一轮没走完（中途点了「回到原文」或关掉窗口）→ 原样接着做，不重排
    const left = Math.max(0, queue.length - idx);
    if (resumed && left > 0) {
      resumed = false;
      open = true;
      el.wrap.classList.remove('hidden');
      render();
      return;
    }
    resumed = false;
    pool = buildPool();
    const due = dueReview(pool);
    const nw = newQueue(pool);
    queue = due.concat(nw);
    idx = 0;
    if (!queue.length) {
      resumed = false;
      el.wrap.classList.remove('hidden');
      open = true;
      el.body.className = 'card-body';
      el.body.innerHTML = '<div class="card-front">今天清空了 🎉</div>' +
        '<div class="card-back"><div class="cb-row"><span class="cb-h">接下来</span>' +
        '<div class="cb-t">明天再来，新的 10 张在等你。</div></div></div>';
      el.count.textContent = '新 0 · 复习 0';
      el.grades.classList.add('hidden');
      el.acts.classList.add('hidden');
      el.hint.textContent = 'Esc 退出';
      return;
    }
    open = true;
    el.wrap.classList.remove('hidden');
    render();
  }

  function finish() {
    close();
  }

  function close() {
    open = false;
    el.wrap.classList.add('hidden');
    flipped = false;
    resumed = idx < queue.length;      // 还没走完就记着，胶囊变成「继续复习 N」
    if (!resumed) { queue = []; idx = 0; }
    syncChip();
  }

  function onKey(e) {
    if (!open) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (e.key === ' ' || e.key === 'Spacebar') { e.preventDefault(); e.stopPropagation(); flip(); return; }
    if (flipped && ['1', '2', '3', '4'].indexOf(e.key) >= 0) {
      e.preventDefault(); e.stopPropagation(); gradeCurrent(Number(e.key) - 1);
    }
  }

  function boot() {
    if (typeof HPStore === 'undefined' || typeof HPMd === 'undefined') return;
    buildUi();
    pool = buildPool();
    syncChip();
    hydrate();                       // 有这套内容的 srs.json 就把磁盘进度接上
    // 笔记改过（新增词条）就重算池子
    setInterval(function () {
      if (open) return;
      const next = buildPool();
      if (next.length !== pool.length) { pool = next; syncChip(); }
    }, 2500);

  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
