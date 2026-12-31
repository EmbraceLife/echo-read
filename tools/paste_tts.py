#!/usr/bin/env python3
"""粘贴生成：把一段文字变成「MP3 + 句级时间轴」。

支持两套 TTS 引擎：
  - edge：Edge TTS（免费、不需要 Key、需要联网），用 SentenceBoundary 直接拿
    每句原文和起止时间。
  - qwen：Qwen 3.1 TTS Flash（阿里云百炼，按 token 计费），走流式 SSE +
    word_timestamp_enabled，用字级时间戳按标点/换行聚合成句级时间轴。

由 serve.py 的 POST /api/paste 通过子进程调用。读 stdin 的 UTF-8 原文，成功时
在 stdout 打一行 JSON：

    {"ok": true, "book": "<collection>/<slug>", "title": "...", "count": 12,
     "duration": 83.2, "audio": "audio/<collection>/<slug>.mp3", ...}

collection 由 --collection 指定：drafts（我的粘贴）、review_cards（复习卡）、lm_eval（模型测评）或 butler_hardware（管家硬件）。

失败时也打 JSON（{"ok": false, "error": "..."}）并以非 0 退出。
"""
import argparse
import asyncio
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

QWEN_MODEL = "qwen-audio-3.1-tts-flash"
QWEN_MODEL_LABEL = "Qwen 3.1 TTS Flash"
QWEN_GENERIC_URL = "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"
QWEN_WORKSPACE_URL = "https://%s.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"

# 单次粘贴允许的最大字数（清洗/拼成朗读稿后）。约 12 万 token，覆盖 5 万～10 万 token 的整份材料。
PASTE_MAX_CLEAN_CHARS = 200000
# 两道引擎的单次请求都有服务端上限：Qwen 3.1 TTS Flash 单次约 2 万「字符」（中文约 1 字算 1.7～2），
# 这里按 9000 字切块；Edge TTS 也按同样大小切，失败面更小。块与块之间自动拼成同一个 chapter。
TTS_CHUNK_CHARS = 9000
QWEN_CHUNK_CHARS = 9000
EDGE_CHUNK_CHARS = 9000
QWEN_TIMEOUT = 600.0

EDGE_VOICE_LABELS = {
    "zh-CN-XiaoxiaoNeural": "晓晓 · 女声",
    "zh-CN-YunxiNeural": "云希 · 男声",
    "zh-CN-XiaoyiNeural": "晓伊 · 女声",
    "en-US-AriaNeural": "Aria · 女声",
    "en-US-GuyNeural": "Guy · 男声",
    "en-US-EmmaNeural": "Emma · 女声",
}

# 已实测支持 word_timestamp_enabled 的 Qwen 3.1 音色
QWEN_VOICE_META = {
    "longyan_v3.1": {"label": "龙颜 · 女声", "gender": "f", "lang": "zh"},
    "yeqinghe_v3.1": {"label": "叶清禾 · 女声", "gender": "f", "lang": "zh"},
    "longze_v3.1": {"label": "龙泽 · 男声", "gender": "m", "lang": "zh"},
    "longanlang_v3.1": {"label": "龙安朗 · 男声", "gender": "m", "lang": "zh"},
    "Ava_v3.1": {"label": "Ava · 女声（英文）", "gender": "f", "lang": "en"},
    "Brian_v3.1": {"label": "Brian · 男声（英文）", "gender": "m", "lang": "en"},
}

_SENT_PUNCT = "。！？!?；;"
_CLOSERS = "”’\"'）)]】」』》〉"
_ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "e.g", "i.e",
    "no", "st", "fig", "eq", "al", "inc", "ltd", "co", "cf", "pp", "vol", "ch",
}


def clean_markdown(raw: str) -> str:
    """把粘贴进来的 Markdown 洗成适合朗读的纯文本（保留原意与段落）。

    - 去掉围栏代码块的反引号行（代码内容本身保留，不丢信息）
    - 图片只留 alt、链接只留文字、HTML 标签去掉
    - 标题 #、引用 >、列表符号 - * + 去掉；有序列表的 1. 留着（念出来就是“一、”）
    - 表格分隔行去掉，单元格之间留空格
    - 加粗 / 斜体 / 行内代码的记号去掉
    """
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"^\s*```.*$", "", text, flags=re.M)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    # 表格分隔行 |---|---|
    text = re.sub(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", "", text, flags=re.M)
    # 表格正文行：| a | b | → a b
    def _table_row(m):
        cells = [c.strip() for c in m.group(1).split("|") if c.strip()]
        return " ".join(cells)
    text = re.sub(r"^\s*\|(.*)\|\s*$", _table_row, text, flags=re.M)
    # 标题 / 引用 / 列表符号 / 分隔线
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*>+\s?", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*([-*_]\s*){3,}$", "", text, flags=re.M)
    text = re.sub(r"<[^>]+>", "", text)
    # 行内记号
    text = text.replace("**", "").replace("__", "").replace("~~", "")
    text = text.replace("`", "")
    text = text.replace("*", "")
    # 行内多余空格 + 空行压缩
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _strip_md_line_start(line: str) -> str:
    """去掉行首的引用、标题、列表符号和加粗开记号，方便识别 Q/A 标签。"""
    s = (line or "").strip()
    while True:
        ns = re.sub(r"^(?:>\s*|#{1,6}\s+|[-*+]\s+|\d+[.)、]\s+)", "", s).strip()
        if ns == s:
            break
        s = ns
    s = re.sub(r"^(?:\*\*|__)\s*", "", s).strip()
    return s


_Q_LABEL_RE = re.compile(
    r"^(?:Q(?:uestion)?|问(?:题)?|正面|Front)\s*\d*\s*(?:\*\*|__)?\s*(?:[:：]|[.．]\s+)\s*(?:\*\*|__)?\s*(.*)$",
    re.I,
)
_A_LABEL_RE = re.compile(
    r"^(?:A(?:nswer)?|答(?:案)?|背面|Back)\s*\d*\s*(?:\*\*|__)?\s*(?:[:：]|[.．]\s+)\s*(?:\*\*|__)?\s*(.*)$",
    re.I,
)


def _match_label(line: str, kind: str):
    """如果这一行是 Q/A 标签行，返回冒号后的文字（可能为空）；否则返回 None。"""
    s = _strip_md_line_start(line)
    m = (_Q_LABEL_RE if kind == "q" else _A_LABEL_RE).match(s)
    return m.group(1).strip() if m else None


def _clean_card_field(text: str, kind: str) -> str:
    """把卡片字段洗成适合保存/朗读的纯文本。"""
    t = clean_markdown(text)
    if kind == "q":
        t = re.sub(r"^\s*(?:Q(?:uestion)?|问(?:题)?|正面|Front)\s*\d*\s*(?:\*\*|__)?\s*(?:[:：]|[.．]\s+)\s*", "", t, count=1, flags=re.I)
        return re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^\s*(?:A(?:nswer)?|答(?:案)?|背面|Back)\s*\d*\s*(?:\*\*|__)?\s*(?:[:：]|[.．]\s+)\s*", "", t, count=1, flags=re.I)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _finish_card(cur: dict, out: list):
    if not cur:
        return
    q = _clean_card_field("\n".join(cur.get("q") or []), "q")
    a = _clean_card_field("\n".join(cur.get("a") or []), "a")
    if q and a:
        out.append({"q": q, "a": a})


def _parse_labeled_cards(lines: list) -> list:
    """解析「Q:/A:」「问题：/答案：」「问：/答：」「Front:/Back:」格式的卡片。"""
    cards = []
    cur = None
    part = None
    for raw_line in lines:
        qm = _match_label(raw_line, "q")
        if qm is not None:
            _finish_card(cur, cards)
            cur = {"q": [qm], "a": []}
            part = "q"
            continue
        am = None if qm is not None else _match_label(raw_line, "a")
        if am is not None and cur is not None:
            cur["a"].append(am)
            part = "a"
            continue
        if cur is None:
            continue
        if re.match(r"^\s*#{1,6}\s+", raw_line):
            # 标签模式里标题通常是分节名，不混进当前卡片的问或答。
            continue
        if part == "q":
            cur["q"].append(raw_line)
        else:
            cur["a"].append(raw_line)
    _finish_card(cur, cards)
    return cards


def _parse_heading_cards(raw: str) -> list:
    """解析「### 问题 + 下面一段答案」格式的卡片（每张卡由一个标题带起）。"""
    lines = raw.splitlines()
    heads = []
    in_code = False
    for i, ln in enumerate(lines):
        st = ln.strip()
        if st.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", ln)
        if m:
            heads.append((i, len(m.group(1)), m.group(2).strip()))
    if not heads:
        return []
    generic = re.compile(r"^(?:解释|说明|答案|解析|补充|备注|例子|示例|answer|explanation|note|example)$", re.I)
    levels = sorted({h[1] for h in heads})
    best = []
    best_lvl = 0
    for lvl in levels:
        cards = []
        for idx, (line_idx, hl, ht) in enumerate(heads):
            if hl != lvl:
                continue
            if generic.match(_clean_card_field(ht, "q")):
                continue
            body_end = len(lines)
            first_child = None
            for later_idx, later_lvl, _ in heads[idx + 1:]:
                if later_lvl <= lvl:
                    body_end = later_idx
                    break
                if first_child is None:
                    first_child = later_idx
            # 容器型标题（如 # 书名 下面马上就是 ## 卡片）正文为空：跳过，交给更深层标题。
            if first_child is not None and not "\n".join(lines[line_idx + 1:first_child]).strip():
                continue
            body = "\n".join(lines[line_idx + 1:body_end])
            q = _clean_card_field(ht, "q")
            a = _clean_card_field(body, "a")
            if q and a:
                cards.append({"q": q, "a": a})
        if cards and (len(cards), lvl) >= (len(best), best_lvl):
            best, best_lvl = cards, lvl
    return best


def _parse_bold_question_cards(raw: str) -> list:
    """解析「**问题？** 下一段答案」这种整行加粗问题的卡片。"""
    bold = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)、]\s+)?(?:\*\*|__)(.+?)(?:\*\*|__)\s*[:：]?\s*$")
    cards = []
    cur = None
    for ln in raw.splitlines():
        m = bold.match(ln)
        if m:
            _finish_card(cur, cards)
            cur = {"q": [m.group(1)], "a": []}
            continue
        if cur is not None:
            cur["a"].append(ln)
    _finish_card(cur, cards)
    return cards


def _front_matter_title(raw: str) -> str:
    """从 YAML front matter 里取 title；没有就返回空字符串。"""
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|$)", raw or "", re.S)
    if not m:
        return ""
    tm = re.search(r"""^title\s*:\s*["']?(.+?)["']?\s*$""", m.group(1), re.M | re.I)
    return re.sub(r"\s+", " ", tm.group(1)).strip() if tm else ""


def _strip_front_matter(raw: str) -> str:
    return re.sub(r"\A---\s*\n.*?\n---\s*(?:\n|$)", "", raw or "", count=1, flags=re.S)


def _first_md_heading(raw: str) -> str:
    for ln in (raw or "").splitlines():
        m = re.match(r"^\s*#\s+(.+?)\s*#*\s*$", ln)
        if m:
            t = _clean_card_field(m.group(1), "q")
            if t:
                return t
    return ""


def parse_qa_cards(raw: str) -> list:
    """把粘贴的 Anki 卡片 Markdown 解析成 [{'q': 问题, 'a': 答案}, ...]。

    支持：
      - Q: / A:、Q：/ A：、Question: / Answer:、问：/ 答：、问题：/ 答案：、Front: / Back:
      - 用 Markdown 标题当问题，标题下面的一段文字当答案（如 ### 问题 + 下一段）
    解析不到时返回空列表。
    """
    raw = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    body = _strip_front_matter(raw)
    labeled = _parse_labeled_cards(body.splitlines())
    if labeled:
        return labeled
    headed = _parse_heading_cards(body)
    bolded = _parse_bold_question_cards(body)
    if headed and bolded:
        return bolded if len(bolded) > len(headed) else headed
    return headed or bolded


def _spoken_card_block(card: dict) -> str:
    """一张问答卡的朗读稿：问题一行、答案一行。

    不在文字里加「问：/答：」前缀 —— 前端问答模板已经会给首句标「问」、末句标「答」，
    再加一遍屏幕上会变成「问 问：…」，听着也啰嗦。
    """
    return (card.get("q") or "").strip() + "\n" + (card.get("a") or "").strip()


def _map_cards_to_sentences(sents: list, blocks: list) -> list:
    """把整篇句子区间分给每张卡片，返回 [(si, siEnd), ...]，首尾相接、不重不漏。"""
    n = len(sents)
    if not blocks or n <= 0:
        return []
    expected = [len(split_sentences(b)) for b in blocks]
    if sum(expected) == n and all(x > 0 for x in expected):
        out = []
        pos = 0
        for k in expected:
            out.append((pos, pos + k - 1))
            pos += k
        return out
    # TTS 的断句和本地 split_sentences 不完全一致时，按清洗后的字符累计比例分配。
    block_lens = [len(re.sub(r"\s+", "", b)) or 1 for b in blocks]
    seg_lens = [len(re.sub(r"\s+", "", s.get("text", ""))) or 1 for s in sents]
    total_b = sum(block_lens)
    total_s = sum(seg_lens)
    out = []
    start = 0
    cum_b = 0
    prefix = []
    acc = 0
    for l in seg_lens:
        acc += l
        prefix.append(acc)
    for i, bl in enumerate(block_lens):
        cum_b += bl
        if i == len(block_lens) - 1:
            end = n - 1
        else:
            target = cum_b / total_b * total_s
            end = next((j for j, v in enumerate(prefix) if v >= target), n - 1)
        if end < start:
            end = start
        if end >= n:
            end = n - 1
        out.append((start, end))
        start = end + 1
        if start >= n:
            start = n - 1
    # 如果后面还有卡片但已经没有句子，就把最后一张卡的 siEnd 拉到末尾。
    if out:
        out[-1] = (min(out[-1][0], n - 1), n - 1)
    return out


def _split_answer(answer: str):
    """多行答案：第一行放一句话回答 a，其余放 explain；单行答案原样放 a。"""
    lines = [ln.strip() for ln in (answer or "").splitlines() if ln.strip()]
    if len(lines) <= 1:
        return (answer or "").strip(), ""
    return lines[0], "\n".join(lines[1:]).strip()


def _short_card_title(q: str, limit: int = 36) -> str:
    t = re.sub(r"\s+", " ", q or "").strip()
    return t if len(t) <= limit else t[:limit - 1] + "…"


def _sentence_spans(text: str):
    """按中英文句末标点、空行/换行切分句子，返回原文下标区间 [start, end)。"""
    spans = []
    n = len(text)
    i = 0
    start = 0

    def flush(end):
        nonlocal start
        if end > start and text[start:end].strip():
            spans.append((start, end))
        start = end

    while i < n:
        c = text[i]
        if c in "\r\n":
            j = i + 1
            while j < n and text[j] in "\r\n \t":
                j += 1
            flush(i)
            start = j
            i = j
            continue
        if c in _SENT_PUNCT or c == "…":
            j = i + 1
            while j < n and (text[j] in _SENT_PUNCT or text[j] == "…"):
                j += 1
            # 单个省略号夹在句子中间时，不把它当句末
            if (c == "…" and j - i < 2 and j < n and
                    not text[j].isspace() and text[j] not in _CLOSERS):
                i = j
                continue
            while j < n and text[j] in _CLOSERS:
                j += 1
            flush(j)
            i = j
            continue
        if c == ".":
            prev = text[i - 1] if i > 0 else ""
            nxt = text[i + 1] if i + 1 < n else ""
            if prev.isdigit() and nxt.isdigit():
                i += 1
                continue
            if prev == "." or nxt == ".":
                i += 1
                continue
            if prev.isalnum() or prev in ")]}":
                k = i - 1
                while k >= 0 and (text[k].isalnum() or text[k] in "'"):
                    k -= 1
                word = text[k + 1:i].lower().strip("'")
                if word in _ABBREV:
                    i += 1
                    continue
            j = i + 1
            while j < n and text[j] in _CLOSERS:
                j += 1
            k = j
            while k < n and text[k] in " \t":
                k += 1
            if k < n and text[k].islower():
                i += 1
                continue
            flush(j)
            i = j
            continue
        i += 1
    flush(n)
    return spans


def split_sentences(text: str) -> list:
    """把文字切成句级片段，保留原文字符（数字、英文、标点不被改写）。"""
    out = []
    for a, b in _sentence_spans(text or ""):
        disp = re.sub(r"\s+", " ", text[a:b]).strip()
        if not disp:
            continue
        norm = re.sub(r"\s+", "", disp)
        if not norm:
            continue
        out.append({"text": disp, "norm_len": len(norm)})
    return out


def _clean_words(words: list) -> list:
    """把 Qwen 字级时间戳整理成按累计字符位置排列的词条列表。"""
    out = []
    pos = 0
    for w in words or []:
        if not isinstance(w, dict):
            continue
        t = str(w.get("text") or "")
        tn = re.sub(r"\s+", "", t)
        if not tn:
            continue
        try:
            st = float(w.get("begin_time", 0)) / 1000.0
            en = float(w.get("end_time", 0)) / 1000.0
        except (TypeError, ValueError):
            continue
        if en < st:
            en = st + 0.02
        out.append({"text": t, "ws": pos, "we": pos + len(tn), "start": st, "end": en})
        pos += len(tn)
    return out


def _map_chunks_to_chars(text: str, chunks: list) -> list:
    """把按比例给出的时间块落到原句的字符区间上。

    返回的每个词条是 {"start", "end", "c0", "c1"}，c0/c1 是原句 text 的
    字符串下标（左闭右开）。所有非空白字符都会被连续覆盖，空格不单独做词；
    这样前端可以直接按 c0..c1 把原句切开，不需要依赖 TTS 的归一化文本。
    """
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    m = len(positions)
    if not m or not chunks:
        return []
    out = []
    last_end = 0
    for ch in chunks:
        f1 = max(0.0, min(1.0, float(ch.get("f1", 0.0))))
        i0 = last_end
        i1 = int(round(f1 * m))
        if i1 <= i0:
            i1 = i0 + 1
        if i1 > m:
            i1 = m
        if i0 >= m:
            if out:
                out[-1]["end"] = round(max(out[-1]["end"], ch["end"]), 3)
            continue
        c0 = positions[i0]
        c1 = positions[i1 - 1] + 1
        st = round(float(ch["start"]), 3)
        en = round(float(ch["end"]), 3)
        if en <= st:
            en = round(st + 0.02, 3)
        if out and out[-1]["c1"] > c0:
            c0 = out[-1]["c1"]
            if c1 <= c0:
                out[-1]["end"] = max(out[-1]["end"], en)
                continue
        out.append({"start": st, "end": en, "c0": c0, "c1": c1})
        last_end = i1
    if out and last_end < m:
        out[-1]["c1"] = positions[-1] + 1
    return out


def build_sentences_from_words(words: list, original_text: str) -> list:
    """把 Qwen 的字级时间戳同时整理成句级时间轴和句内词级时间轴。

    Qwen 的 sentence 事件按约 120 字切块，不等于句号级句子；而且 words 会把
    句末标点和下一句首字合并成一个词（如 “。短”）。这里：
    1. 按原文句子切出每个句子；
    2. 把每个 Qwen 词条按字符位置分到所属句子；跨句的词条按字符比例拆开
       （句号的时间归上一句，下一句首字从后半段时间开始）；
    3. 把句内词条映射成原句字符区间 c0/c1，供前端做词级高亮；
    4. 句子开始时间取第一个词的时间，结束时间取最后一个词的时间；随后
       normalize_sentences() 仍会把相邻句首尾接起来，供跳转和循环使用。
    """
    entries = _clean_words(words)
    if not entries:
        return []
    orig = split_sentences(original_text)
    if not orig:
        wtext = "".join(e["text"] for e in entries)
        return [{"text": wtext, "start": round(entries[0]["start"], 3),
                 "end": round(entries[-1]["end"], 3),
                 "words": [{"start": round(entries[0]["start"], 3),
                            "end": round(entries[-1]["end"], 3),
                            "c0": 0, "c1": len(wtext)}]}]

    word_norm = "".join(e["text"] for e in entries)
    word_norm = re.sub(r"\s+", "", word_norm)
    orig_norm = re.sub(r"\s+", "", original_text or "")
    total_words = entries[-1]["we"]
    total_orig = sum(s["norm_len"] for s in orig)

    if word_norm == orig_norm:
        ranges = []
        pos = 0
        for s in orig:
            ranges.append((pos, pos + s["norm_len"]))
            pos += s["norm_len"]
    else:
        # TTS 做了数字/符号归一化（例如 3.14 → 三点一四）导致长度不同时，
        # 按累计字符比例分配句子区间；句内再按比例映射到原文字符。
        bounds = [0]
        cum = 0
        for s in orig:
            cum += s["norm_len"]
            bounds.append(int(round(cum / total_orig * total_words)) if total_orig else 0)
        bounds[-1] = total_words
        for i in range(1, len(bounds)):
            if bounds[i] < bounds[i - 1]:
                bounds[i] = bounds[i - 1]
        ranges = [(bounds[i], bounds[i + 1]) for i in range(len(orig))]

    out = []
    ei = 0
    n_entries = len(entries)
    for s, (a, b) in zip(orig, ranges):
        while ei < n_entries and entries[ei]["we"] <= a:
            ei += 1
        chunks = []
        denom = b - a
        k = ei
        while denom > 0 and k < n_entries and entries[k]["ws"] < b:
            e = entries[k]
            lo = max(e["ws"], a)
            hi = min(e["we"], b)
            if hi > lo:
                span_len = e["we"] - e["ws"]
                dur = max(e["end"] - e["start"], 0.01)
                t0 = e["start"] + dur * (lo - e["ws"]) / span_len
                t1 = e["start"] + dur * (hi - e["ws"]) / span_len
                if t1 <= t0:
                    t1 = t0 + 0.01
                chunks.append({
                    "f0": (lo - a) / denom,
                    "f1": (hi - a) / denom,
                    "start": t0,
                    "end": t1,
                })
            k += 1
        wout = _map_chunks_to_chars(s["text"], chunks)
        st = wout[0]["start"] if wout else None
        en = wout[-1]["end"] if wout else None
        out.append({"text": s["text"], "start": st, "end": en, "words": wout})

    # 极端情况下某个句子没有分到词（比如空白句/极短句）：用邻居时间兜底，
    # 至少保证这一句仍有一个覆盖整句的词条，不会在朗读时消失。
    prev_end = 0.0
    for i, seg in enumerate(out):
        if seg["start"] is None or not seg["words"]:
            st = round(max(prev_end, 0.0), 3)
            nxt = None
            for later in out[i + 1:]:
                if later["start"] is not None:
                    nxt = later["start"]
                    break
            en = round(nxt, 3) if (nxt is not None and nxt > st + 0.05) else round(st + 0.2, 3)
            seg["start"] = st
            seg["end"] = en
            seg["words"] = [{"start": st, "end": en, "c0": 0, "c1": len(seg["text"])}]
        prev_end = seg["end"]
    return out


def _pack_text_units(units: list, limit: int) -> list:
    """把段落/卡片/句子按 limit 字贪心拼成若干块，优先不拆开一个完整单元。"""
    chunks = []
    cur = []
    cur_len = 0

    def flush():
        nonlocal cur, cur_len
        if cur:
            chunks.append("\n\n".join(cur).strip())
            cur = []
            cur_len = 0

    def add_piece(piece: str):
        nonlocal cur_len
        piece = (piece or "").strip()
        if not piece:
            return
        extra = len(piece) + (2 if cur else 0)
        if cur and cur_len + extra > limit:
            flush()
            extra = len(piece)
        cur.append(piece)
        cur_len += extra

    for unit in units or []:
        unit = (unit or "").strip()
        if not unit:
            continue
        if len(unit) <= limit:
            add_piece(unit)
            continue
        paras = [x.strip() for x in re.split(r"\n\s*\n", unit) if x.strip()]
        if len(paras) > 1:
            for para in paras:
                if len(para) <= limit:
                    add_piece(para)
                else:
                    sents = [x["text"].strip() for x in split_sentences(para)]
                    if sents and all(len(x) <= limit for x in sents):
                        for sen in sents:
                            add_piece(sen)
                    else:
                        for k in range(0, len(para), limit):
                            add_piece(para[k:k + limit])
        else:
            sents = [x["text"].strip() for x in split_sentences(unit)]
            if sents and all(len(x) <= limit for x in sents):
                for sen in sents:
                    add_piece(sen)
            else:
                for k in range(0, len(unit), limit):
                    add_piece(unit[k:k + limit])
    flush()
    return chunks


def split_tts_chunks(text: str, blocks: list = None, limit: int = TTS_CHUNK_CHARS) -> list:
    """按卡片块（问答模式）或空行段落（普通文本）切成不超过 limit 字的 TTS 块。"""
    if blocks:
        units = [b for b in blocks if (b or "").strip()]
    else:
        units = [x.strip() for x in re.split(r"\n\s*\n", text or "") if x.strip()]
    return _pack_text_units(units, limit) or ([text.strip()] if text and text.strip() else [])


def _id3v2_length(data: bytes) -> int:
    if len(data) >= 10 and data[:3] == b"ID3":
        sz = data[6:10]
        size = (sz[0] << 21) | (sz[1] << 14) | (sz[2] << 7) | sz[3]
        return 10 + size + (10 if data[5] & 0x10 else 0)
    return 0


def _strip_id3v2(data: bytes) -> bytes:
    n = _id3v2_length(data)
    return data[n:] if 0 < n < len(data) else data


_MP3_BR_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
_MP3_BR_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]


def _mp3_bitrate_bps(data: bytes) -> int:
    """读第一帧 MPEG Audio Layer III 的码率（Edge 48kbps / Qwen 160kbps 都是 CBR）。"""
    b = _strip_id3v2(data)
    for i in range(min(len(b) - 4, 4096)):
        if b[i] == 0xFF and (b[i + 1] & 0xE0) == 0xE0:
            h = int.from_bytes(b[i:i + 4], "big")
            ver = (h >> 19) & 3
            layer = (h >> 17) & 3
            bri = (h >> 12) & 0xF
            sri = (h >> 10) & 3
            if bri in (0, 15) or sri == 3 or layer != 1:
                continue
            table = _MP3_BR_V1_L3 if ver == 3 else _MP3_BR_V2_L3
            kbps = table[bri]
            if kbps:
                return kbps * 1000
    return 0


def _mp3_duration(data: bytes, fallback: float = 0.0) -> float:
    """按 CBR 字节数算时长（秒）；ID3 头不算播放时间。"""
    b = _strip_id3v2(data)
    bps = _mp3_bitrate_bps(data)
    if b and bps:
        return round(len(b) * 8.0 / bps, 3)
    return round(float(fallback or 0.0), 3)


def edge_synth_long(text: str, voice: str, rate: str, blocks: list = None):
    """Edge TTS 长文：按 9000 字分块合成，再拼成同一段 MP3 + 连续时间轴。"""
    chunks = split_tts_chunks(text, blocks=blocks, limit=EDGE_CHUNK_CHARS)
    if len(chunks) <= 1:
        return asyncio.run(synth(text, voice, rate))
    audio_parts = []
    all_sents = []
    offset = 0.0
    for idx, ch in enumerate(chunks):
        last_err = None
        audio = None
        sents = None
        for attempt in range(2):
            try:
                audio, sents = asyncio.run(synth(ch, voice, rate))
                if not audio or not sents:
                    raise RuntimeError("Edge TTS 没有返回音频或句级时间戳")
                break
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(1.0)
        if not audio or not sents:
            raise last_err or RuntimeError("Edge TTS 没有返回音频")
        dur = _mp3_duration(audio, fallback=(sents[-1]["end"] if sents else 0.0))
        for seg in sents:
            seg = dict(seg)
            seg["start"] = round(float(seg["start"]) + offset, 3)
            seg["end"] = round(float(seg["end"]) + offset, 3)
            all_sents.append(seg)
        audio_parts.append(audio if idx == 0 else _strip_id3v2(audio))
        offset += dur
    return b"".join(audio_parts), all_sents


def qwen_synth_long(text: str, voice: str, rate: float, key: str, workspace: str = "",
                    timeout: float = QWEN_TIMEOUT, blocks: list = None):
    """Qwen 3.1 TTS Flash 长文：按 9000 字分块并发请求，拼成同一段 MP3 + 连续词/句时间轴。"""
    chunks = split_tts_chunks(text, blocks=blocks, limit=QWEN_CHUNK_CHARS)
    if len(chunks) <= 1:
        return qwen_synth(text, voice, rate, key, workspace, timeout=timeout)

    def run_chunk(ch: str):
        last_err = None
        for attempt in range(2):
            try:
                return qwen_synth(ch, voice, rate, key, workspace, timeout=timeout)
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(2.0)
        raise last_err

    results = [None] * len(chunks)
    err = None
    with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as ex:
        fut_map = {ex.submit(run_chunk, ch): i for i, ch in enumerate(chunks)}
        for fut in as_completed(fut_map):
            i = fut_map[fut]
            try:
                results[i] = fut.result()
            except Exception as e:
                if err is None:
                    err = e
    if err is not None:
        raise err

    audio_parts = []
    all_sents = []
    usage_total = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "characters": 0}
    offset = 0.0
    used_voice = voice
    last_rid = ""
    for idx, (audio, sents, usage, qvoice, rid) in enumerate(results):
        if idx == 0:
            used_voice = qvoice
            last_rid = rid
        for k in usage_total:
            usage_total[k] += int((usage or {}).get(k) or 0)
        dur = _mp3_duration(audio, fallback=(sents[-1]["end"] if sents else 0.0))
        for seg in sents:
            seg = dict(seg)
            seg["start"] = round(float(seg["start"]) + offset, 3)
            seg["end"] = round(float(seg["end"]) + offset, 3)
            if seg.get("words"):
                seg["words"] = [
                    dict(w, start=round(float(w["start"]) + offset, 3),
                         end=round(float(w["end"]) + offset, 3))
                    for w in seg["words"]
                ]
            all_sents.append(seg)
        audio_parts.append(audio if idx == 0 else _strip_id3v2(audio))
        offset += dur
    audio = b"".join(audio_parts)
    if not audio:
        raise RuntimeError("Qwen TTS 没有返回音频，请再试一次。")
    return audio, all_sents, usage_total, used_voice, last_rid


def pick_voice(text: str, voice: str) -> str:
    """voice=auto 时按文字里汉字多不多选中文/英文默认音色。"""
    v = (voice or "").strip()
    if v and v != "auto":
        return v
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return "zh-CN-XiaoxiaoNeural" if (cjk >= 4 and cjk >= len(text.replace("\n", "")) * 0.08) else "en-US-AriaNeural"


def edge_rate(speed: float) -> str:
    """1.0× → +0%；0.9× → -10%；1.2× → +20%。"""
    pct = round((float(speed) - 1.0) * 100)
    return ("+%d%%" % pct) if pct >= 0 else ("%d%%" % pct)


def friendly_error(e: Exception) -> str:
    s = str(e) or e.__class__.__name__
    low = s.lower()
    net_keys = ("connect", "network", "dns", "getaddrinfo", "timeout", "timed out",
                "ssl", "websocket", "handshake", "closed", "server", "403", "429",
                "502", "503", "refused", "unreachable", "proxy")
    brief = re.sub(r"\s+", " ", s)[:160]
    if any(k in low for k in net_keys):
        return "Edge TTS 需要联网才能合成，现在连不上微软朗读服务（%s）。检查网络后再试一次。" % brief
    return "Edge TTS 合成失败：%s" % brief


def friendly_qwen_error(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        detail = raw
        try:
            obj = json.loads(raw)
            detail = str(obj.get("message") or obj.get("error") or raw)
        except Exception:
            pass
        detail = re.sub(r"\s+", " ", detail)[:220]
        hint = ""
        if e.code in (401, 403):
            hint = "（请检查百炼 API Key 是否正确、模型是否已开通）"
        elif e.code in (400, 404):
            hint = "（请检查百炼业务空间 ID 是否填对、模型是否已开通）"
        return "Qwen TTS 调用失败（HTTP %s）%s：%s" % (e.code, hint, detail or "无详细信息")
    s = re.sub(r"\s+", " ", str(e) or e.__class__.__name__)[:220]
    low = s.lower()
    if any(k in low for k in ("timed out", "timeout", "urlopen error", "connection",
                              "network", "refused", "reset", "ssl", "nodename")):
        return "Qwen TTS 连不上阿里云百炼服务（%s）。检查网络后再试一次。" % s
    return "Qwen TTS 合成失败：%s" % s


def qwen_voice_for(voice: str, text: str) -> str:
    """把 Edge 音色 / auto 映射成 Qwen 3.1 音色，用于自动兜底。"""
    v = (voice or "").strip()
    if v in QWEN_VOICE_META:
        return v
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    is_zh = cjk >= 4 and cjk >= len((text or "").replace("\n", "")) * 0.08
    low = v.lower()
    if v and v != "auto":
        male = ("yunxi" in low) or ("guy" in low)
        english = low.startswith("en-")
        if english:
            return "Brian_v3.1" if male else "Ava_v3.1"
        return "longze_v3.1" if male else "longyan_v3.1"
    return "longyan_v3.1" if is_zh else "Ava_v3.1"


def voice_label(engine: str, voice: str) -> str:
    if engine == "qwen":
        return (QWEN_VOICE_META.get(voice) or {}).get("label") or voice or "自动"
    return EDGE_VOICE_LABELS.get(voice, voice or "自动")


async def synth(text: str, voice: str, rate: str):
    """调 Edge TTS，一次拿回 MP3 字节 + 句级时间戳。"""
    import edge_tts

    tts = edge_tts.Communicate(text, voice=voice, rate=rate, boundary="SentenceBoundary")
    audio_parts = []
    sents = []
    async for chunk in tts.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            audio_parts.append(chunk["data"])
        elif ctype == "SentenceBoundary":
            off = chunk.get("offset", 0) / 1e7
            dur = chunk.get("duration", 0) / 1e7
            line = re.sub(r"\s+", " ", chunk.get("text", "")).strip()
            if line:
                sents.append({"text": line, "start": round(off, 3), "end": round(off + dur, 3)})
    return b"".join(audio_parts), sents


def normalize_sentences(sents: list, duration: float) -> list:
    """整理句级时间轴：按时间排序；相邻句首尾相接；末句不超过音频真实时长。"""
    sents = sorted([s for s in sents if s.get("text")], key=lambda s: s["start"])
    if not sents:
        return []
    for s in sents:
        if s["start"] < 0:
            s["start"] = 0.0
    for i, s in enumerate(sents):
        if i + 1 < len(sents):
            nxt = sents[i + 1]["start"]
            s["end"] = round(max(s["start"] + 0.05, nxt), 3)
        else:
            tail = duration if duration and duration > s["start"] else s["end"]
            s["end"] = round(max(s["start"] + 0.05, tail), 3)
        s["start"] = round(s["start"], 2)
        s["end"] = round(s["end"], 2)
    # 去掉因取整造成的零长度句
    out = []
    for s in sents:
        if s["end"] <= s["start"]:
            s["end"] = round(s["start"] + 0.05, 2)
        out.append(s)
    return out


def write_atomic(path: str, data: bytes):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def write_json(path: str, obj):
    write_atomic(path, (json.dumps(obj, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def _read_bailian_config(root: str):
    """从 EchoRead 的 data/llm_config.json 读百炼 Key 和可选业务空间 ID。"""
    key = ""
    workspace = ""
    try:
        with open(os.path.join(root, "data", "llm_config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        prov = ((cfg.get("providers") or {}).get("bailian") or {})
        key = str(prov.get("api_key") or "").strip()
        workspace = str(prov.get("workspace_id") or "").strip()
    except Exception:
        pass
    key = key or (os.environ.get("DASHSCOPE_API_KEY") or "").strip()
    workspace = workspace or (os.environ.get("BAILIAN_WORKSPACE_ID") or "").strip()
    return key, workspace


def qwen_endpoint(workspace: str) -> str:
    ws = re.sub(r"[^A-Za-z0-9_-]", "", (workspace or "").strip())
    if ws:
        return QWEN_WORKSPACE_URL % ws
    return QWEN_GENERIC_URL


def qwen_synth(text: str, voice: str, rate: float, key: str, workspace: str = "",
               timeout: float = 180.0):
    """调 Qwen 3.1 TTS Flash 流式 SSE，返回 (MP3 字节, 句级时间轴, usage)。"""
    if not voice:
        voice = "longyan_v3.1"
    if voice not in QWEN_VOICE_META:
        voice = qwen_voice_for(voice, text)
    payload = {
        "model": QWEN_MODEL,
        "input": {
            "text": text,
            "voice": voice,
            "format": "mp3",
            "sample_rate": 24000,
            "rate": round(max(0.5, min(2.0, float(rate or 1.0))), 3),
            "word_timestamp_enabled": True,
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        qwen_endpoint(workspace), data=body, method="POST",
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "X-DashScope-SSE": "enable",
            "Accept": "text/event-stream",
        },
    )

    audio_parts = []
    words_by_idx = {}
    usage = {}
    request_id = ""
    stop_flag = {"done": False}

    def handle_event(raw: str):
        nonlocal usage, request_id
        s = (raw or "").strip()
        if not s or s == "[DONE]":
            return
        try:
            obj = json.loads(s)
        except Exception:
            return
        if not isinstance(obj, dict):
            return
        if obj.get("request_id"):
            request_id = str(obj["request_id"])
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        out = obj.get("output") if isinstance(obj.get("output"), dict) else {}
        if obj.get("code") and not out:
            raise RuntimeError(str(obj.get("message") or obj.get("code")))
        audio_obj = out.get("audio") if isinstance(out.get("audio"), dict) else {}
        ad = audio_obj.get("data") or ""
        if ad:
            try:
                audio_parts.append(base64.b64decode(ad))
            except Exception:
                raise RuntimeError("Qwen TTS 返回的音频块不是合法 Base64")
        sent = out.get("sentence") if isinstance(out.get("sentence"), dict) else {}
        idx = sent.get("index")
        ws = sent.get("words")
        if isinstance(idx, int) and isinstance(ws, list) and ws:
            prev = words_by_idx.get(idx) or []
            if len(ws) >= len(prev):
                words_by_idx[idx] = ws
        if out.get("finish_reason") == "stop":
            stop_flag["done"] = True

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/event-stream" not in ctype:
            raw = resp.read().decode("utf-8", "replace")
            try:
                obj = json.loads(raw)
            except Exception:
                raise RuntimeError("Qwen TTS 返回不是流式事件：" + raw[:160])
            if obj.get("code") or obj.get("message"):
                raise RuntimeError(str(obj.get("message") or obj.get("code")))
            raise RuntimeError("Qwen TTS 没有返回流式音频事件")
        data_lines = []
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
            if line == "":
                if data_lines:
                    handle_event("\n".join(data_lines))
                    data_lines = []
                if stop_flag["done"]:
                    break
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines and not stop_flag["done"]:
            handle_event("\n".join(data_lines))

    audio = b"".join(audio_parts)
    if not audio:
        raise RuntimeError("Qwen TTS 没有返回音频，请再试一次。")
    words = []
    for idx in sorted(words_by_idx):
        words.extend(words_by_idx[idx])
    if not words:
        raise RuntimeError("Qwen TTS 没有返回字级时间戳（这个音色可能不支持时间戳），请换一个音色或改用 Edge TTS。")
    sents = build_sentences_from_words(words, text)
    if not sents:
        raise RuntimeError("Qwen TTS 没有生成可用的句级时间轴，请再试一次。")
    usage = usage if isinstance(usage, dict) else {}
    usage = {k: int(usage.get(k) or 0)
             for k in ("input_tokens", "output_tokens", "total_tokens", "characters")}
    if not usage["total_tokens"]:
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    return audio, sents, usage, voice, request_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="EchoRead 根目录（serve.py 的 ROOT）")
    ap.add_argument("--slug", required=True, help="草稿 id，例如 20261226-183512（纯小写字母数字和连字符）")
    ap.add_argument("--title", default="", help="标题；留空就用第一行文字")
    ap.add_argument("--voice", default="auto", help="音色名；auto 自动选")
    ap.add_argument("--rate", type=float, default=1.0, help="语速倍数，1.0 正常")
    ap.add_argument("--engine", default="auto", choices=("auto", "edge", "qwen"),
                    help="auto=Edge 优先失败转 Qwen；edge=只用 Edge；qwen=只用 Qwen")
    ap.add_argument("--mode", default="text", choices=("text", "cards"),
                    help="text=普通文本；cards=问答卡片（每张卡生成本章问答按钮）")
    ap.add_argument("--collection", default="drafts", choices=("drafts", "review_cards", "lm_eval", "butler_hardware"),
                    help="drafts=我的粘贴；review_cards=复习卡（长期收集）；lm_eval=模型测评（Argument Lens 朗读）")
    args = ap.parse_args()

    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        mode = args.mode
        cards = []
        card_blocks = []
        if mode == "cards":
            cards = parse_qa_cards(raw)
            if not cards:
                print(json.dumps({"ok": False, "error": "没有解析到问答卡片。请用「问题：… / 答案：…」「Q: … / A: …」「问：… / 答：…」，或「## 问题 + 下一段答案」或整行加粗的问题；每张卡都要有答案。"}, ensure_ascii=False))
                return 2
            card_blocks = [_spoken_card_block(c) for c in cards]
            text = "\n\n".join(card_blocks)
        else:
            text = clean_markdown(raw)
        if not text.strip():
            print(json.dumps({"ok": False, "error": "粘贴的文字清洗后是空的，没有可朗读的内容。"}, ensure_ascii=False))
            return 2
        if len(text) > PASTE_MAX_CLEAN_CHARS:
            msg = "文字太长了（%s后 %d 字，上限约 20 万字、约 12 万 token），请分两段粘贴。"
            msg = msg % (("卡片朗读稿" if mode == "cards" else "清洗"), len(text))
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            return 2
        slug = re.sub(r"[^a-z0-9_-]", "", args.slug.lower())
        if not slug:
            print(json.dumps({"ok": False, "error": "内部错误：草稿编号不合法。"}, ensure_ascii=False))
            return 2
        title = re.sub(r"\s+", " ", args.title or "").strip()
        if not title:
            if mode == "cards":
                cand = _front_matter_title(raw) or _first_md_heading(raw) or cards[0]["q"] or "问答卡片"
                cand = re.sub(r"\s+", " ", cand).strip() or "问答卡片"
            else:
                cand = next((ln.strip() for ln in text.split("\n") if ln.strip()), "粘贴朗读")
            title = cand[:28] + ("…" if len(cand) > 28 else "")

        engine = args.engine
        raw_voice = (args.voice or "auto").strip()
        is_qwen_voice = raw_voice in QWEN_VOICE_META
        edge_voice = None
        used_engine = ""
        used_voice = ""
        audio = b""
        sents = []
        usage = None
        fallback_from = ""
        fallback_reason = ""

        t0 = time.time()
        if engine in ("auto", "edge"):
            edge_voice = pick_voice(text, "auto" if is_qwen_voice else raw_voice)
            try:
                _blocks = card_blocks if mode == "cards" else None
                audio, sents = edge_synth_long(text, edge_voice, edge_rate(args.rate), blocks=_blocks)
                if not audio:
                    raise RuntimeError("Edge TTS 没有返回音频")
                if not sents:
                    raise RuntimeError("Edge TTS 没有返回句级时间戳")
                used_engine = "edge"
                used_voice = edge_voice
            except ModuleNotFoundError as e:
                err = "这台电脑的 Python 环境里没装 edge-tts（%s）。需要用装了 edge-tts 的 py312 解释器运行。" % e
                if engine == "edge":
                    print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
                    return 3
                fallback_reason = err
                engine = "qwen"
            except Exception as e:
                err = friendly_error(e)
                if engine == "edge":
                    print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
                    return 3
                fallback_reason = err
                engine = "qwen"

        if engine == "qwen":
            key, workspace = _read_bailian_config(os.path.abspath(args.root))
            if not key:
                msg = "还没配置阿里云百炼 API Key，请到 EchoRead 设置里填写后再用 Qwen TTS。"
                if fallback_reason:
                    msg = "Edge TTS 失败（%s）；%s" % (fallback_reason, msg)
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
                return 4
            qvoice = raw_voice if is_qwen_voice else qwen_voice_for(raw_voice, text)
            try:
                _blocks = card_blocks if mode == "cards" else None
                audio, sents, usage, qvoice, _rid = qwen_synth_long(
                    text, qvoice, args.rate, key, workspace, timeout=QWEN_TIMEOUT, blocks=_blocks)
                used_engine = "qwen"
                used_voice = qvoice
                if fallback_reason:
                    fallback_from = "edge"
            except Exception as e:
                err = friendly_qwen_error(e)
                if fallback_reason:
                    err = "Edge TTS 失败（%s）；自动改用 Qwen 3.1 TTS Flash 也失败（%s）" % (fallback_reason, err)
                print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
                return 5

        synth_ms = int((time.time() - t0) * 1000)
        root = os.path.abspath(args.root)
        collection = args.collection
        book_id = "%s/%s" % (collection, slug)
        audio_rel = "audio/%s/%s.mp3" % (collection, slug)
        audio_abs = os.path.join(root, "audio", collection, slug + ".mp3")
        data_dir = os.path.join(root, "data", collection, slug)
        write_atomic(audio_abs, audio)

        try:
            from build_data import probe_duration
            duration = probe_duration(audio_abs)
        except Exception:
            duration = None
        if not duration or duration <= 0:
            duration = round(sents[-1]["end"] + 0.2, 2)
        sents = normalize_sentences(sents, duration)

        is_qwen = used_engine == "qwen"
        engine_label = QWEN_MODEL_LABEL if is_qwen else "Edge TTS"
        mode_label = "问答卡片" if mode == "cards" else "粘贴生成"
        if is_qwen:
            source = "Qwen 3.1 TTS Flash · %s（词级时间戳同步）" % mode_label
            model = QWEN_MODEL
        else:
            source = "Edge TTS · %s（SentenceBoundary 时间戳）" % mode_label
            model = "edge-tts"

        qa_count = 0
        qa_rel = "data/%s/%s/qa.json" % (collection, slug)
        if mode == "cards":
            ranges = _map_cards_to_sentences(sents, card_blocks)
            items = []
            for i, (card, (si, si_end)) in enumerate(zip(cards, ranges)):
                a_one, explain = _split_answer(card["a"])
                items.append({
                    "id": "q%02d" % (i + 1),
                    "si": int(si),
                    "siEnd": int(si_end),
                    "title": _short_card_title(card["q"]),
                    "q": card["q"],
                    "a": a_one,
                    "explain": explain,
                })
            qa_count = len(items)
            qa_doc = {
                "v": 1,
                "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "chapters": {"1": {"title": title, "items": items}},
            }
            write_json(os.path.join(data_dir, "qa.json"), qa_doc)

        meta = {
            "book": book_id,
            "chapter": 1,
            "title": title,
            "audio": audio_rel,
            "duration": duration,
            "leadMs": 500,
            "source": source,
            "tts_engine": used_engine,
            "tts_model": model,
            "paste_mode": mode,
        }
        if qa_count:
            meta["qa_count"] = qa_count
        sentences = {
            "meta": meta,
            "segments": [
                dict(
                    {"id": i, "start": s["start"], "end": s["end"], "text": s["text"], "src": [i]},
                    **({"words": s["words"]} if s.get("words") else {}),
                )
                for i, s in enumerate(sents)
            ],
        }
        index = {
            "book": book_id,
            "title": title,
            "leadMs": 500,
            "mode": mode,
            "chapters": [{
                "chapter": 1,
                "title": title,
                "audio": audio_rel,
                "data": "data/%s/%s/ch01.sentences.json" % (collection, slug),
                "duration": duration,
                "count": len(sents),
            }],
        }
        if qa_count:
            index["qa"] = qa_rel
        write_json(os.path.join(data_dir, "ch01.sentences.json"), sentences)
        write_json(os.path.join(data_dir, "index.json"), index)

        out = {
            "ok": True,
            "book": book_id,
            "title": title,
            "chapter": 1,
            "count": len(sents),
            "duration": duration,
            "audio": audio_rel,
            "voice": used_voice,
            "voice_label": voice_label(used_engine, used_voice),
            "engine": used_engine,
            "model": model,
            "model_label": engine_label,
            "mode": mode,
            "elapsed_ms": synth_ms,
        }
        if qa_count:
            out["qa_count"] = qa_count
        if is_qwen:
            out["tts_usage"] = usage or {}
        if fallback_from == "edge":
            out["fallback_from"] = "edge"
            out["fallback_error"] = fallback_reason[:240]
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": "内部错误：%s" % e}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())