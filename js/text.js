/* ------------------------------------------------------------------
   text.js —— 词的归一化、分词、注释匹配
   规则：
   1) 词条统一小写、去首尾标点、弯引号转直引号 → PriveT 与 privet 同一个 key
   2) 短语必须连续 N 个词一字不差，最长优先
   ------------------------------------------------------------------ */
const HPText = (function () {

  const WORDCH = /[a-z0-9']/i;

  function normToken(raw) {
    return raw
      .replace(/[’‘]/g, "'")
      .replace(/[“”]/g, '"')
      .toLowerCase()
      .replace(/[^a-z0-9'-]/g, '')    // 只留字母、数字、撇号、连字符（good-for-nothing 要保住）
      .replace(/^[^a-z0-9]+/, '')     // 去掉开头的撇号/连字符
      .replace(/[^a-z0-9]+$/, '');    // 去掉结尾的撇号/连字符
  }

  function tokenize(text) {
    return text.split(/\s+/).filter(Boolean).map(function (raw) {
      return { raw: raw, key: normToken(raw) };
    });
  }

  /* 在一句里找出所有命中，返回 [{s,e,key}]，s/e 是 token 下标 */
  function markSentence(tokens, entryMap, maxPhraseLen) {
    const norms = tokens.map(function (t) { return t.key; });
    const marks = [];
    let i = 0;
    while (i < norms.length) {
      if (!norms[i]) { i++; continue; }
      let hit = null;

      // 短语：从最长开始试
      const maxL = Math.min(maxPhraseLen, norms.length - i);
      for (let L = maxL; L >= 2; L--) {
        let ok = true;
        const parts = [];
        for (let k = 0; k < L; k++) {
          if (!norms[i + k]) { ok = false; break; }
          parts.push(norms[i + k]);
        }
        if (!ok) continue;
        const key = 'p:' + parts.join(' ');
        if (entryMap.has(key)) { hit = { s: i, e: i + L - 1, key: key }; break; }
      }

      // 单词
      if (!hit) {
        const key = 'w:' + norms[i];
        if (entryMap.has(key)) hit = { s: i, e: i, key: key };
      }

      if (hit) { marks.push(hit); i = hit.e + 1; }
      else { i++; }
    }
    return marks;
  }

  /* 一整章的匹配结果：给每个句子一份 marks，同时建一个 key → 出现位置的索引 */
  function buildChapter(segments, entryMap, maxPhraseLen) {
    const perSentence = [];
    const index = new Map();

    segments.forEach(function (seg, si) {
      seg.tokens = tokenize(seg.text);
      const marks = markSentence(seg.tokens, entryMap, maxPhraseLen);
      perSentence.push(marks);
      marks.forEach(function (m) {
        if (!index.has(m.key)) index.set(m.key, []);
        index.get(m.key).push({ s: si, t0: m.s, t1: m.e });
      });
    });

    return { marks: perSentence, index: index };
  }

  function fmtTime(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function looksClickable(raw) {
    return WORDCH.test(raw);
  }

  return {
    normToken: normToken,
    tokenize: tokenize,
    markSentence: markSentence,
    buildChapter: buildChapter,
    fmtTime: fmtTime,
    looksClickable: looksClickable
  };
})();
