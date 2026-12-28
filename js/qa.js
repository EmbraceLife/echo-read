/* ==========================================================================
   qa.js —— 每章问答清单（数据存在 data/<book>/qa.json）
   一个问答 = 一个问题句 + 一段回答，记在 [si, siEnd] 这两句上：
     - 正文里起点句挂「问」、终点句挂「答」；点「问」/「答」打开编辑面板（跟词卡同一套 Markdown 渲染）
     - 右侧滑出面板列出本章所有问答的一句话提示；悬停高亮对应那句，点一条就跳到起点句开始播
   回答总结 = 一句话回答（字段 a，卡片背面第一行）+ 展开说明（字段 explain，分点解释，可选）。
   面板、标签、编辑都改同一份数据（qa.json），改完由本地 serve.py 的 /api/qa 写回磁盘。
   点清单一条 = 聚焦这组问答（app.js 的 focusQa）：读完自动停，⟲ / 循环 3 遍 也只针对它。
   这一轮只做“找问答 + 定起止 + 写总结”，不接卡片、不进复习队列。
   ========================================================================== */
window.HPQa = (function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var LOCAL = /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(location.host);

  var HOOKS = {
    jump: function () {},        // (item) => 聚焦这组问答：跳到起点句开始播，读完自动停
    rerender: function () {},    // () => 让正文重新画一遍（标签变了）
    changed: function () {},     // (item) => 某条问答的标题 / 内容改了（聚焦小条上的标题跟着刷新）
    toast: function () {}
  };

  var bookId = '';
  var qaPath = '';
  var DOC = { v: 1, updatedAt: null, chapters: {} };
  var chapter = null;            // 当前章号（数字）
  var EDIT = null;               // {ch, id, isNew, draft}
  var activeId = null;           // 清单里当前高亮 / 最近点过的那一条
  var listOpen = false;
  var postTimer = null;
  var saveTimer = null;
  var autoBusy = false;          // 正在让 AI 模型自动分节
  var autoPending = null;        // 等待用户二次确认后的动作

  var el = {
    listBtn: $('qaListBtn'),
    list: $('qaList'),
    listMeta: $('qaListMeta'),
    listBody: $('qaListBody'),
    listClose: $('qaListClose'),
    panel: $('qaPanel'),
    head: $('qaHead'),
    meta: $('qaMeta'),
    edit: $('qaEdit'),
    view: $('qaView'),
    title: $('qaTitle'),
    question: $('qaQuestion'),
    core: $('qaCore'),
    explain: $('qaExplain'),
    viewTitle: $('qaViewTitle'),
    viewQ: $('qaViewQ'),
    viewCore: $('qaViewCore'),
    viewExplain: $('qaViewExplain'),
    btnRender: $('qaRender'),
    btnEdit: $('qaEditBtn'),
    btnSave: $('qaSave'),
    btnPlay: $('qaPlay'),
    btnDel: $('qaDel'),
    btnClose: $('qaClose'),
    autoRow: document.querySelector('.qa-auto-row'),
    autoBtn: $('qaAutoBtn'),
    autoStatus: $('qaAutoStatus'),
    confirm: $('qaConfirm'),
    confirmText: $('qaConfirmText'),
    confirmCancel: $('qaConfirmCancel'),
    confirmOk: $('qaConfirmOk')
  };

  /* ---------------- 数据小工具 ---------------- */
  function chapterKey(ch) { return String(Number(ch)); }

  function chapterDoc(ch) {
    if (!DOC.chapters || typeof DOC.chapters !== 'object') DOC.chapters = {};
    var k = chapterKey(ch);
    if (!DOC.chapters[k] || typeof DOC.chapters[k] !== 'object') DOC.chapters[k] = {};
    if (!Array.isArray(DOC.chapters[k].items)) DOC.chapters[k].items = [];
    return DOC.chapters[k];
  }

  function itemsOf(ch) {
    if (ch == null) return [];
    var c = DOC.chapters && DOC.chapters[chapterKey(ch)];
    return (c && Array.isArray(c.items)) ? c.items : [];
  }

  function bySi(a, b) { return (a.si - b.si) || (a.siEnd - b.siEnd); }

  function findItem(ch, id) {
    var arr = itemsOf(ch);
    for (var i = 0; i < arr.length; i++) if (arr[i].id === id) return arr[i];
    return null;
  }

  function nextId(ch) {
    var max = 0;
    itemsOf(ch).forEach(function (it) {
      var m = /^q(\d+)$/.exec(it.id || '');
      if (m) max = Math.max(max, parseInt(m[1], 10));
    });
    var n = max + 1;
    var id = 'q' + (n < 10 ? '0' + n : String(n));
    while (findItem(ch, id)) { n++; id = 'q' + (n < 10 ? '0' + n : String(n)); }
    return id;
  }

  /* 回答总结统一成两块：a = 一句话回答（第一行）；explain = 展开说明（分点解释，可选）。
     旧数据里整段总结都写在 a（多行分点）且没有 explain：把第一行当一句话回答，其余挪进展开说明。 */
  function normAnswer(rawA, rawE) {
    var a = String(rawA || '');
    var ex = String(rawE || '');
    if (!ex.trim() && /\n/.test(a.trim())) {
      var lines = a.trim().split(/\r?\n/);
      var first = lines.shift().trim();
      first = first.replace(/^[-*]\s+/, '').replace(/\*\*/g, '').trim();
      ex = lines.join('\n').replace(/^\s+|\s+$/g, '');
      a = first;
    }
    return { a: a.trim(), explain: ex.replace(/\s+$/, '') };
  }

  function sanitize(raw) {
    var out = { v: 1, updatedAt: null, chapters: {} };
    if (!raw || typeof raw !== 'object') return out;
    out.updatedAt = raw.updatedAt || null;
    var chs = raw.chapters;
    if (!chs || typeof chs !== 'object') return out;
    Object.keys(chs).forEach(function (k) {
      var c = chs[k];
      if (!c || !Array.isArray(c.items)) return;
      var seen = {};
      var items = [];
      c.items.forEach(function (it) {
        if (!it || typeof it !== 'object') return;
        var si = Number(it.si), siEnd = Number(it.siEnd);
        if (!isFinite(si) || si < 0) return;
        if (!isFinite(siEnd) || siEnd < si) siEnd = si;
        var id = String(it.id || '');
        if (!id || seen[id]) id = 'q' + (items.length + 1);
        seen[id] = 1;
        var ans = normAnswer(it.a, it.explain);
        var item = {
          id: id, si: si, siEnd: siEnd,
          title: String(it.title || ''),
          q: String(it.q || ''),
          a: ans.a,
          explain: ans.explain
        };
        if (it.kind === 'toc') item.kind = 'toc';   // 自动分节的小节（不是人工问答）
        items.push(item);
      });
      items.sort(bySi);
      if (items.length) {
        out.chapters[chapterKey(k)] = { title: String(c.title || ''), items: items };
      }
    });
    return out;
  }

  /* ---------------- 读写 ---------------- */
  function localKey() { return 'hp-qa-v1:' + bookId; }

  var cardTimer = null;

  function notifyCards() {
    if (!window.HPCards || typeof window.HPCards.refresh !== 'function') return;
    clearTimeout(cardTimer);
    cardTimer = setTimeout(function () {
      try { window.HPCards.refresh(); } catch (e) {}
    }, 180);
  }

  function persistLocal() {
    try { localStorage.setItem(localKey(), JSON.stringify(DOC)); } catch (e) {}
    notifyCards();
  }

  function postDisk() {
    if (!LOCAL || !bookId) return Promise.resolve(false);
    return fetch('/api/qa?book=' + encodeURIComponent(bookId), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(DOC)
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        if (!res || !res.ok) throw new Error('server said no');
        return true;
      })
      .catch(function (e) {
        console.warn('[qa] 写回 qa.json 失败', e);
        HOOKS.toast('问答清单没写进 qa.json：本地服务还在跑吗？（改动先留在浏览器里）', 3200);
        return false;
      });
  }

  /* 输入时用：浏览器里立刻存，磁盘防抖 500ms */
  function queueSave() {
    persistLocal();
    clearTimeout(saveTimer);
    saveTimer = setTimeout(function () { clearTimeout(postTimer); postDisk(); }, 500);
  }

  /* 保存按钮 / 删除 / 关闭面板时用：马上写盘 */
  function flushSave(showToast) {
    persistLocal();
    clearTimeout(saveTimer);
    clearTimeout(postTimer);
    return postDisk().then(function (ok) {
      if (ok && showToast) HOOKS.toast('已保存到 qa.json');
      return ok;
    });
  }

  function setContext(id, path) {
    bookId = id || '';
    qaPath = path || '';
    DOC = sanitize({});
    activeId = null;
  }

  function load(done) {
    var finished = false;
    function finish(doc) {
      if (finished) return;
      finished = true;
      DOC = sanitize(doc);
      persistLocal();
      renderList();
      if (done) done();
    }
    function fromLocal() {
      try {
        var s = localStorage.getItem(localKey());
        if (s) { finish(JSON.parse(s)); return true; }
      } catch (e) {}
      return false;
    }
    if (!qaPath) { if (!fromLocal()) finish({}); return; }
    fetch(qaPath + '?v=' + Date.now(), { cache: 'no-cache' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (doc) { finish(doc); })
      .catch(function (e) {
        console.warn('[qa] 读不到 qa.json，退回浏览器里的副本', e);
        if (!fromLocal()) finish({});
      });
  }

  /* ---------------- 当前章切换 / 正文标签 ---------------- */
  function onChapter(ch) {
    chapter = (ch == null || !isFinite(Number(ch))) ? null : Number(ch);
    renderList();
  }

  /* 第 si 句上要挂哪些问答标签：起点挂「问」，终点挂「答」 */
  function tagsAt(ch, si) {
    var out = [];
    itemsOf(ch).forEach(function (it) {
      if (it.kind === 'toc') return;              // 自动分节只在清单里当目录，不在正文挂「问 / 答」标签
      if (it.si === si) out.push({ kind: 'q', id: it.id });
      if (it.siEnd === si) out.push({ kind: 'a', id: it.id });
    });
    return out;
  }

  /* ---------------- 右侧清单 ---------------- */
  function countOf(ch) { return itemsOf(ch).length; }

  /* 给卡片复习模块的原料：所有非目录问答条目（含粘贴生成的卡片和手工问答） */
  function cardItems() {
    var out = [];
    Object.keys(DOC.chapters || {}).forEach(function (k) {
      var ch = Number(k);
      if (!isFinite(ch)) return;
      itemsOf(ch).forEach(function (it) {
        if (!it || it.kind === 'toc') return;
        if (!(it.q || it.title || it.a)) return;
        out.push({
          ch: ch, id: it.id, si: it.si, siEnd: it.siEnd,
          title: it.title || '', q: it.q || '', a: it.a || '', explain: it.explain || ''
        });
      });
    });
    return out;
  }

  function positionList() {
    var top = $('top');
    if (!top) return;
    el.list.style.top = Math.max(0, top.getBoundingClientRect().bottom) + 'px';
  }

  function updateAutoUI() {
    if (!el.autoRow || !el.autoBtn) return;
    var show = LOCAL && chapter != null && !!bookId;
    el.autoRow.classList.toggle('hidden', !show);
    if (!show) return;
    var n = chapter == null ? 0 : countOf(chapter);
    el.autoBtn.disabled = autoBusy;
    el.autoBtn.textContent = autoBusy ? '正在自动分节…' : (n ? '♻ 重新自动分节' : '✨ 自动分节');
    el.autoBtn.title = n
      ? ('这一章已有 ' + n + ' 条问答；重新自动分节会先让你确认，确认后才会覆盖')
      : '让 AI 模型按内容把本章自动分成若干小节';
  }

  function setAutoStatus(msg) {
    if (el.autoStatus) el.autoStatus.textContent = msg || '';
  }

  function renderList() {
    // 底部按钮上的条数
    var n = chapter == null ? 0 : countOf(chapter);
    if (el.listBtn) el.listBtn.textContent = n ? ('问答清单 ' + n) : '问答清单';
    updateAutoUI();

    if (chapter == null) {
      el.listMeta.textContent = '';
      el.listBody.innerHTML = '';
      return;
    }
    el.listMeta.textContent = '第 ' + chapter + ' 章 · ' + n + ' 条';

    var arr = itemsOf(chapter).slice().sort(bySi);
    el.listBody.innerHTML = '';
    if (!arr.length) {
      var p = document.createElement('p');
      p.className = 'qa-list-empty';
      p.textContent = '这一章还没有问答。点上面的「✨ 自动分节」，可以根据正文自动分出小节目录（默认用便宜的 Qwen3.7-Flash，失败会自动换模型）；也可以按住 Ctrl（或 ⌘）点一句，选「问 · 开头 Q」，再在回答最后一句选「答 · 结尾 1」。';
      el.listBody.appendChild(p);
      return;
    }
    arr.forEach(function (it, i) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'qa-item' + (it.id === activeId ? ' cur' : '');
      b.dataset.id = it.id;
      b.title = '第 ' + (it.si + 1) + ' 句 → 第 ' + (it.siEnd + 1) + ' 句 · 点一下从问句开始播';

      var num = document.createElement('span');
      num.className = 'qa-num';
      num.textContent = (i + 1 < 10 ? '0' : '') + (i + 1);

      var txt = document.createElement('span');
      txt.className = 'qa-title';
      txt.textContent = it.title || it.q || ('第 ' + (it.si + 1) + ' 句');

      b.appendChild(num);
      b.appendChild(txt);

      b.addEventListener('mouseenter', function () { hoverLine(it.si, true); });
      b.addEventListener('mouseleave', function () { hoverLine(it.si, false); });
      b.addEventListener('focus', function () { hoverLine(it.si, true); });
      b.addEventListener('blur', function () { hoverLine(it.si, false); });
      b.addEventListener('click', function () { jumpToItem(it); });

      el.listBody.appendChild(b);
    });
  }

  function hoverLine(si, on) {
    var stage = $('stage');
    if (!stage) return;
    var line = stage.querySelector('.line[data-i="' + si + '"]');
    if (line) line.classList.toggle('qa-hover', !!on);
  }

  function markCurrent(id, scroll) {
    activeId = id;
    if (!el.listBody) return;
    var nodes = el.listBody.querySelectorAll('.qa-item');
    for (var i = 0; i < nodes.length; i++) {
      var on = nodes[i].dataset.id === id;
      nodes[i].classList.toggle('cur', on);
      if (on && scroll && listOpen) {
        try { nodes[i].scrollIntoView({ block: 'nearest' }); } catch (e) {}
      }
    }
  }

  /* 播放/跳句时让右侧目录跟着亮到当前所在小节（只有自动分节章节才自动跟随） */
  function followSentence(si) {
    if (chapter == null) return;
    var arr = itemsOf(chapter);
    var hasToc = false, hit = null;
    for (var i = 0; i < arr.length; i++) {
      if (arr[i].kind !== 'toc') continue;
      hasToc = true;
      if (si >= arr[i].si && si <= arr[i].siEnd) { hit = arr[i]; break; }
    }
    if (!hasToc || !hit) return;
    if (activeId !== hit.id) markCurrent(hit.id, true);
  }

  /* 把某个小节内容换成自动分节的结果（同时更新本地缓存与界面） */
  function setChapterItems(ch, items) {
    var k = chapterKey(ch);
    var oldTitle = (DOC.chapters && DOC.chapters[k] && DOC.chapters[k].title) || '';
    var tmp = sanitize({ chapters: {} });
    tmp.chapters[k] = { title: oldTitle, items: items || [] };
    var clean = sanitize(tmp);
    if (clean.chapters[k]) DOC.chapters[k] = clean.chapters[k];
    else DOC.chapters[k] = { title: oldTitle, items: [] };
    if (EDIT && String(EDIT.ch) === k) {
      EDIT = null;
      if (el.panel) el.panel.classList.add('hidden');
    }
    activeId = null;
    persistLocal();
    renderList();
    HOOKS.rerender();
  }

  function jumpToItem(it) {
    if (!it) return;
    markCurrent(it.id);
    HOOKS.jump(it);
  }

  function openList() {
    if (listOpen) return;
    listOpen = true;
    positionList();
    renderList();
    el.list.classList.add('open');
    el.list.setAttribute('aria-hidden', 'false');
    document.body.classList.add('qa-list-open');
  }

  function closeList() {
    if (!listOpen) return;
    listOpen = false;
    el.list.classList.remove('open');
    el.list.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('qa-list-open');
  }

  function toggleList() { if (listOpen) closeList(); else openList(); }
  function isListOpen() { return listOpen; }

  /* ---------------- 编辑面板 ---------------- */
  function setMode(view) {
    el.edit.classList.toggle('hidden', view);
    el.view.classList.toggle('hidden', !view);
    el.btnRender.classList.toggle('hidden', view);
    el.btnEdit.classList.toggle('hidden', !view);
  }

  function fillEditor(item) {
    el.title.value = item.title || '';
    el.question.value = item.q || '';
    el.core.value = item.a || '';
    el.explain.value = item.explain || '';
  }

  function currentItem() {
    if (!EDIT) return null;
    if (EDIT.isNew) return EDIT.draft;
    return findItem(EDIT.ch, EDIT.id);
  }

  function applyFields(item) {
    item.title = el.title.value.trim();
    item.q = el.question.value.replace(/\s+$/, '');
    item.a = el.core.value.replace(/\s+/g, ' ').trim();          // 一句话回答只留一行
    item.explain = el.explain.value.replace(/\s+$/, '');
  }

  function openEditor(ch, id) {
    var it = findItem(ch, id);
    if (!it) return;
    var sorted = itemsOf(ch).slice().sort(bySi);
    var n = -1;
    for (var i = 0; i < sorted.length; i++) if (sorted[i].id === it.id) n = i;
    EDIT = { ch: Number(ch), id: it.id, isNew: false };
    if (it.kind === 'toc') {
      el.head.textContent = '自动小节';
      el.meta.textContent = '第 ' + ch + ' 章 · 本节第 ' + (it.si + 1) + ' 句 → 第 ' + (it.siEnd + 1) + ' 句 · 标题可改，保存后清单同步更新';
    } else {
      el.head.textContent = n >= 0 ? ('问答 ' + (n + 1) + ' / ' + sorted.length) : '问答';
      el.meta.textContent = '第 ' + ch + ' 章 · 问题第 ' + (it.si + 1) + ' 句 → 回答结尾第 ' + (it.siEnd + 1) + ' 句';
    }
    el.btnDel.classList.remove('hidden');
    el.btnDel.dataset.armed = '';
    el.btnDel.textContent = '删除这条问答';
    fillEditor(it);
    setMode(false);
    el.panel.classList.remove('hidden');
    markCurrent(it.id);
    setTimeout(function () { try { el.question.focus(); } catch (e) {} }, 180);
  }

  /* Q / 1 在正文里标完一对起止句 → 弹一个空白草稿，点「保存」才真正进清单 */
  function openNew(ch, si, siEnd) {
    if (si == null || siEnd == null || Number(siEnd) < Number(si)) return;
    var id = nextId(ch);
    var draft = { id: id, si: Number(si), siEnd: Number(siEnd), title: '', q: '', a: '', explain: '' };
    EDIT = { ch: Number(ch), id: id, isNew: true, draft: draft };
    el.head.textContent = '新的问答';
    el.meta.textContent = '第 ' + ch + ' 章 · 问题第 ' + (Number(si) + 1) + ' 句 → 回答结尾第 ' + (Number(siEnd) + 1) + ' 句 · 写完点「保存」才会进清单';
    el.btnDel.classList.add('hidden');
    fillEditor(draft);
    setMode(false);
    el.panel.classList.remove('hidden');
    setTimeout(function () { try { el.question.focus(); } catch (e) {} }, 180);
  }

  function isEditorOpen() { return !!EDIT && !el.panel.classList.contains('hidden'); }

  /* 写进数据：已有的就地改；新的第一次保存才入列（并让正文把「问」「答」标签补上） */
  function commitFields(opts) {
    if (!EDIT) return null;
    var item = currentItem();
    if (!item) return null;
    applyFields(item);
    if (!item.title) {
      // 没写一句话提示就用问题开头顶上，清单里总得认得出是哪条
      var fallback = (item.q || '').replace(/\s+/g, ' ').trim();
      item.title = fallback ? fallback.slice(0, 26) : ('第 ' + (item.si + 1) + ' 句的问答');
    }
    if (EDIT.isNew) {
      if (!item.q.trim() && !item.a.trim() && !item.explain.trim()) {
        if (!(opts && opts.quiet)) HOOKS.toast('先写点问题或回答，再保存');
        return null;
      }
      var arr = chapterDoc(EDIT.ch).items;
      var exists = false;
      for (var i = 0; i < arr.length; i++) if (arr[i].id === item.id) exists = true;
      if (!exists) arr.push(item);
      arr.sort(bySi);
      EDIT.isNew = false;
      EDIT.draft = null;
      el.btnDel.classList.remove('hidden');
      el.btnDel.dataset.armed = '';
      el.btnDel.textContent = '删除这条问答';
      el.head.textContent = '问答';
      renderList();
      markCurrent(item.id);
      HOOKS.rerender();
      HOOKS.changed(item);
    }
    return item;
  }

  function onInput() {
    if (!EDIT) return;
    var item = currentItem();
    if (!item) return;
    applyFields(item);
    if (!EDIT.isNew) {
      queueSave();
      renderList();
      HOOKS.changed(item);       // 聚焦小条上的标题跟着实时变
    }
  }

  function saveNow(showToast) {
    var item = commitFields();
    if (!item) return;
    return flushSave(showToast);
  }

  /* ⌘/Ctrl + 回车 或 点「渲染 Markdown」 */
  function renderMarkdown() {
    if (!EDIT) return;
    var item = commitFields();
    if (!item) return;
    flushSave(false);
    el.viewTitle.textContent = item.title || '（还没有一句话提示）';
    el.viewQ.innerHTML = HPMd.toHtml((item.q || '').trim() || '（还没写问题）');
    el.viewCore.textContent = (item.a || '').trim() || '（还没写一句话回答）';
    var ex = (item.explain || '').trim();
    el.viewExplain.classList.toggle('hidden', !ex);
    el.viewExplain.innerHTML = ex ? HPMd.toHtml(ex) : '';
    setMode(true);
    el.panel.scrollTop = 0;
  }

  function backToEdit() {
    if (!EDIT) return;
    setMode(false);
    setTimeout(function () { try { el.question.focus(); } catch (e) {} }, 80);
  }

  /* 关编辑面板：有改动先存（空草稿直接丢掉） */
  function closeEditor() {
    if (!EDIT) {
      el.panel.classList.add('hidden');
      return;
    }
    var item = currentItem();
    if (EDIT.isNew) {
      commitFields({ quiet: true });        // 空白草稿会返回 null，不落盘
      flushSave(false);
    } else if (item) {
      applyFields(item);
      flushSave(false);
    }
    EDIT = null;
    el.panel.classList.add('hidden');
    renderList();
  }

  function deleteCurrent() {
    if (!EDIT) return;
    if (EDIT.isNew) { closeEditor(); return; }
    var item = currentItem();
    if (!item) return;
    if (el.btnDel.dataset.armed !== '1') {
      el.btnDel.dataset.armed = '1';
      el.btnDel.textContent = '再点一次确认删除';
      setTimeout(function () {
        if (!EDIT) return;
        el.btnDel.dataset.armed = '';
        el.btnDel.textContent = '删除这条问答';
      }, 2800);
      return;
    }
    var arr = chapterDoc(EDIT.ch).items;
    for (var i = 0; i < arr.length; i++) {
      if (arr[i] === item) { arr.splice(i, 1); break; }
    }
    if (activeId === item.id) activeId = null;
    EDIT = null;
    el.panel.classList.add('hidden');
    flushSave(false);
    renderList();
    HOOKS.rerender();
    HOOKS.toast('已删除这条问答');
  }

  /* ---------------- 自动分节（多模型 AI） ---------------- */
  function closeConfirm() {
    autoPending = null;
    if (el.confirm) el.confirm.classList.add('hidden');
  }

  function askConfirm(count, onOk) {
    if (!el.confirm) { if (window.confirm('这一章已有 ' + count + ' 条问答，重新分节会覆盖它们。继续吗？')) onOk(); return; }
    autoPending = onOk;
    el.confirmText.textContent =
      '这一章已经有 ' + count + ' 条问答（可能是你手动写的问答，也可能是之前自动分的小节）。\n\n' +
      '重新自动分节会用 AI 模型新生成的小节，替换掉本章全部问答；原来的内容不会保留，也不能恢复。\n\n' +
      '确定要继续吗？';
    el.confirm.classList.remove('hidden');
    setTimeout(function () { try { el.confirmCancel.focus(); } catch (e) {} }, 30);
  }

  function fmtInt(n) {
    n = Number(n) || 0;
    return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }
  function fmtCost(v) {
    v = Number(v) || 0;
    if (v === 0) return '¥0';
    if (v < 0.0001) return '¥' + v.toFixed(6);
    if (v < 0.01) return '¥' + v.toFixed(4);
    return '¥' + v.toFixed(3);
  }
  function fmtUsage(u) {
    if (!u || typeof u !== 'object') return '';
    var parts = [fmtInt(u.total_tokens) + ' tokens'];
    var hitPct = Math.round((Number(u.cache_hit_rate) || 0) * 100);
    parts.push('缓存命中 ' + fmtInt(u.cache_hit_tokens) + '（' + hitPct + '%）');
    parts.push(fmtCost(u.cost_cny));
    if (u.latency_ms != null) parts.push((Number(u.latency_ms) / 1000).toFixed(1) + 's');
    return parts.join(' · ');
  }
  function usageEvent() {
    try { document.dispatchEvent(new CustomEvent('hp-usage')); } catch (e) {}
  }

  function autoSectionRequest(force) {
    if (autoBusy || chapter == null || !LOCAL || !bookId) return;
    autoBusy = true;
    setAutoStatus('正在让 AI 模型分节…');
    updateAutoUI();
    var reqCh = Number(chapter);
    fetch('/api/auto-sections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ book: bookId, chapter: reqCh, force: !!force })
    })
      .then(function (r) {
        return r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; })
          .then(function (j) { return { status: r.status, j: j || {} }; });
      })
      .then(function (res) {
        var j = res.j;
        if (!force && (j.code === 'exists' || res.status === 409)) {
          autoBusy = false;
          updateAutoUI();
          setAutoStatus('');
          askConfirm(Number(j.count) || 0, function () { autoSectionRequest(true); });
          return;
        }
        if (!j.ok) throw new Error(j.error || ('HTTP ' + res.status));
        var items = Array.isArray(j.items) ? j.items : [];
        setChapterItems(reqCh, items);
        autoBusy = false;
        updateAutoUI();
        var modelName = j.model_label || j.model || '';
        var u = j.usage || null;
        var st = '已分成 ' + items.length + ' 节';
        if (modelName) st += ' · ' + modelName;
        var us = fmtUsage(u);
        if (us) st += ' · ' + us;
        if (j.fallback_used && Array.isArray(j.attempts)) {
          var fail = j.attempts.filter(function (a) { return !a.ok && a.error; })[0];
          if (fail) st += '（' + (fail.model_label || fail.model || '主模型') + ' 没成，已自动换模型）';
        }
        setAutoStatus(st);
        var tmsg = '自动分节好了：' + items.length + ' 节';
        if (modelName) tmsg += ' · ' + modelName;
        if (u && u.total_tokens != null) {
          tmsg += ' · ' + fmtInt(u.total_tokens) + ' tokens · 缓存命中 ' + Math.round((Number(u.cache_hit_rate) || 0) * 100) + '% · ' + fmtCost(u.cost_cny);
        }
        if (j.fallback_used) {
          var fail2 = Array.isArray(j.attempts) ? j.attempts.filter(function (a) { return !a.ok && a.error; })[0] : null;
          if (fail2) tmsg += '（' + (fail2.model_label || fail2.model || '主模型') + ' 没成，已自动改用 ' + modelName + '）';
        }
        HOOKS.toast(tmsg, j.fallback_used ? 5600 : 4000);
        usageEvent();
      })
      .catch(function (e) {
        autoBusy = false;
        updateAutoUI();
        setAutoStatus('');
        usageEvent();
        var msg = (e && e.message) ? e.message : '自动分节失败，请再试一次';
        HOOKS.toast(msg, 5600);
      });
  }

  function onAutoClick() {
    if (autoBusy || chapter == null || !LOCAL || !bookId) return;
    var n = countOf(chapter);
    if (!n) { autoSectionRequest(false); return; }
    askConfirm(n, function () { autoSectionRequest(true); });
  }

  /* ---------------- 事件绑定 ---------------- */
  function bind() {
    if (!el.panel || !el.list) return;

    if (el.listBtn) el.listBtn.addEventListener('click', toggleList);
    el.listClose.addEventListener('click', closeList);
    if (el.autoBtn) el.autoBtn.addEventListener('click', onAutoClick);
    if (el.confirmCancel) el.confirmCancel.addEventListener('click', closeConfirm);
    if (el.confirmOk) el.confirmOk.addEventListener('click', function () {
      var cb = autoPending;
      closeConfirm();
      if (cb) cb();
    });
    if (el.confirm) el.confirm.addEventListener('click', function (e) {
      if (e.target === el.confirm) closeConfirm();
    });

    el.btnClose.addEventListener('click', closeEditor);
    el.btnSave.addEventListener('click', function () { saveNow(true); });
    el.btnRender.addEventListener('click', renderMarkdown);
    el.btnEdit.addEventListener('click', backToEdit);
    el.btnDel.addEventListener('click', deleteCurrent);
    el.btnPlay.addEventListener('click', function () {
      var item = currentItem();
      if (!item) return;
      if (EDIT) markCurrent(item.id);
      HOOKS.jump(item);
    });

    [el.title, el.question, el.core, el.explain].forEach(function (inp) {
      inp.addEventListener('input', onInput);
    });

    // W：打开 / 关闭本章问答清单（别在打字、卡片复习、黑屏时抢键）
    window.addEventListener('keydown', function (e) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key !== 'w' && e.key !== 'W') return;
      var tag = (e.target && e.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      var cw = document.querySelector('.card-wrap');
      if (cw && !cw.classList.contains('hidden')) return;
      var bo = $('blackout');
      if (bo && !bo.classList.contains('hidden')) return;
      if (!el.panel.classList.contains('hidden')) return;
      e.preventDefault();
      toggleList();
    });

    window.addEventListener('resize', function () { if (listOpen) positionList(); });
  }

  /* ---------------- 对外接口 ---------------- */
  function setHooks(h) {
    if (!h) return;
    Object.keys(HOOKS).forEach(function (k) {
      if (typeof h[k] === 'function') HOOKS[k] = h[k];
    });
  }

  bind();

  return {
    setContext: setContext,
    load: load,
    onChapter: onChapter,
    tagsAt: tagsAt,
    countOf: countOf,
    cardItems: cardItems,
    setHooks: setHooks,
    openEditor: openEditor,
    openNew: openNew,
    closeEditor: closeEditor,
    isEditorOpen: isEditorOpen,
    renderMarkdown: renderMarkdown,
    toggleList: toggleList,
    openList: openList,
    closeList: closeList,
    isListOpen: isListOpen,
    followSentence: followSentence,
    setChapterItems: setChapterItems
  };
})();