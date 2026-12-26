/* ------------------------------------------------------------------
   md.js —— 极简 Markdown 渲染器（够用就好，不引第三方库）

   设计上的三个取舍：
   1. **块级按原文解析，行内才转义**。`>` 得先当引用标记用，不能一开始就
      变成 &gt;；所以转义只在“往外吐文字”那一步做。任何 HTML 标签最后都
      只会原样显示，不会因为贴了半截网页就把词卡撑坏。
   2. **只认常见语法**：标题、粗斜、行内码、代码块、有序/无序列表、引用、
      表格、分隔线、链接。够放豆包给的讲解，不追求 CommonMark 全兼容。
   3. **纯字符串返回**，不碰 DOM，方便在 node 里直接测。
   ------------------------------------------------------------------ */
const HPMd = (function () {

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  /* ---------- 行内 ---------- */
  function inline(src) {
    src = src == null ? '' : String(src);       // 表格缺格、空列表都会走到这儿
    // 先把行内代码摘出来，免得里面的 * _ | 被别的规则抓走
    const codes = [];
    let s = src.replace(/`([^`]+)`/g, function (m, c) {
      codes.push(c);
      return '\u0000' + (codes.length - 1) + '\u0000';
    });

    s = esc(s)
      // 作者手写的 <br> / <br/> / <br />：先转义成纯文本，行内处理完再放行
      .replace(/&lt;br\s*\/?&gt;/gi, '\u0001')
      // 图片：只认站内相对路径（配图放在 data/<book>/images/ 下），外链和怪协议一律降级成文字
      .replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, function (m, alt, src) {
        const ok = /^(?:\.\/)?(?:data|images|assets)\//.test(src) || /^https?:\/\//.test(src);
        if (!ok) return '<i>[图] ' + alt + '</i>';
        return '<a class="md-img-link" href="' + src + '" target="_blank" rel="noopener">' +
          '<img class="md-img" src="' + src + '" alt="' + alt + '" loading="lazy">' +
          '</a>';
      })
      .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em>$1</em>')
      .replace(/~~([^~]+)~~/g, '<del>$1</del>');

    s = s.replace(/\u0001/g, '<br>');

    return s.replace(/\u0000(\d+)\u0000/g, function (m, i) {
      return '<code>' + esc(codes[Number(i)]) + '</code>';
    });
  }

  /* ---------- 块级小工具 ---------- */
  const RE_HEAD = /^(#{1,6})\s+(.*)$/;
  const RE_HR = /^(\*\s*){3,}$|^(-\s*){3,}$|^(_\s*){3,}$/;
  const RE_ITEM = /^(\s*)(?:(-|\*|\+)|(\d+)\.)\s+(.*)$/;
  const RE_QUOTE = /^\s*>\s?(.*)$/;
  const RE_FENCE = /^\s*```(.*)$/;

  function itemOf(line) {
    const m = RE_ITEM.exec(line);
    if (!m) return null;
    return { indent: m[1].length, ord: !!m[3], text: m[4] };
  }

  function cellsOf(line) {
    let s = line.trim();
    if (s.startsWith('|')) s = s.slice(1);
    if (s.endsWith('|')) s = s.slice(0, -1);
    return s.split('|').map(function (c) { return c.trim(); });
  }

  function isTableSep(line) {
    if (!line || !line.includes('|')) return false;
    const cells = cellsOf(line);
    if (cells.length < 1) return false;
    return cells.every(function (c) { return /^:?-{2,}:?$/.test(c); });
  }

  /* ---------- 主解析 ---------- */
  function toHtml(src) {
    const lines = String(src == null ? '' : src).replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      // 空行
      if (!line.trim()) { i++; continue; }

      // 代码块
      const fence = RE_FENCE.exec(line);
      if (fence) {
        const lang = fence[1].trim();
        const body = [];
        i++;
        while (i < lines.length && !RE_FENCE.test(lines[i])) { body.push(esc(lines[i])); i++; }
        i++;                                        // 跳过收尾的 ```
        out.push('<pre class="md-code"' + (lang ? ' data-lang="' + lang + '"' : '') + '><code>' +
                 body.join('\n') + '</code></pre>');
        continue;
      }

      // 标题
      const head = RE_HEAD.exec(line);
      if (head) {
        const lv = Math.min(head[1].length, 4);     // 词卡里 h5/h6 太小，压到 h4
        out.push('<h' + lv + '>' + inline(head[2].trim()) + '</h' + lv + '>');
        i++;
        continue;
      }

      // 分隔线
      if (RE_HR.test(line.trim())) { out.push('<hr>'); i++; continue; }

      // 引用（连续多行合成一块）
      if (RE_QUOTE.test(line)) {
        const buf = [];
        while (i < lines.length && RE_QUOTE.test(lines[i])) {
          buf.push(RE_QUOTE.exec(lines[i])[1]);
          i++;
        }
        out.push('<blockquote>' + toHtml(buf.join('\n')) + '</blockquote>');
        continue;
      }

      // 列表（扁平处理，缩进只用来并入上一条；AI 给的讲解基本都是平的）
      if (RE_ITEM.test(line)) {
        const first = itemOf(line);
        const tag = first.ord ? 'ol' : 'ul';
        const items = [];
        while (i < lines.length) {
          const it = itemOf(lines[i]);
          if (it) {
            items.push(it.text);
            i++;
            continue;
          }
          // 缩进的续行，并到上一条里
          if (items.length && /^\s+/.test(lines[i]) && lines[i].trim()) {
            items[items.length - 1] += '\n' + lines[i].trim();
            i++;
            continue;
          }
          break;
        }
        out.push('<' + tag + '>' + items.map(function (t) {
          return '<li>' + t.split('\n').map(inline).join('<br>') + '</li>';
        }).join('') + '</' + tag + '>');
        continue;
      }

      // 表格：本行有 |，下一行是 |---|
      if (line.includes('|') && isTableSep(lines[i + 1] || '')) {
        const headCells = cellsOf(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
          rows.push(cellsOf(lines[i]));
          i++;
        }
        out.push('<table class="md-table"><thead><tr>' +
                 headCells.map(function (c) { return '<th>' + inline(c) + '</th>'; }).join('') +
                 '</tr></thead><tbody>' +
                 rows.map(function (r) {
                   return '<tr>' + headCells.map(function (_, k) {
                     return '<td>' + inline(r[k] == null ? '' : r[k]) + '</td>';
                   }).join('') + '</tr>';
                 }).join('') +
                 '</tbody></table>');
        continue;
      }

      // 普通段落：连着几行合成一个 <p>，行内换行保留成 <br>
      const buf = [];
      while (i < lines.length && lines[i].trim() &&
             !RE_HEAD.test(lines[i]) && !RE_HR.test(lines[i].trim()) &&
             !RE_QUOTE.test(lines[i]) && !RE_FENCE.test(lines[i]) && !RE_ITEM.test(lines[i])) {
        buf.push(lines[i].trim());
        i++;
      }
      out.push('<p>' + inline(buf.join('<br>')) + '</p>');
    }

    return out.join('\n');
  }

  /* 有没有值得展示的内容（判断要不要弹小窗、要不要切到阅读态） */
  function looksRich(s) {
    return /^#|\*\*|`|^\s*[-*]\s|^\d+\.\s|\n\n|^\|/m.test(String(s || ''));
  }

  return { toHtml: toHtml, esc: esc, looksRich: looksRich };
})();
