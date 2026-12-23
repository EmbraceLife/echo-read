#!/usr/bin/env python3
"""build_data.py —— 把「带时间戳的转写」整理成 App 能吃的句子文件 + 索引。

为什么需要这一步：
    Whisper 这类工具吐出来的是「碎片」——它按停顿切，一句话常被切成三四块
    （"Mr." / "and Mrs." / "Dursley of Number 4 ..."），而且时间戳标在碎片上。
    阅读器要的是「一句一行」，点哪句就跳哪句，所以必须先把碎片粘回整句，
    再取第一块的 start 和最后一块的 end 当这句的时间轴。

输入（两种都认）：
    1) 列表：[{"text": "...", "timestamp": "00:11.340-00:11.820"}, ...]
    2) objects 输出：{"segments": [{"start": 11.34, "end": 11.82, "text": "..."}, ...]}

输出（三级目录：来源 / 书或课 / 章）：
    data/<source>/<book>/chNN.sentences.json  —— {"meta": {...}, "segments": [...]}
    data/<source>/<book>/index.json          —— 这套内容的章节登记表

用法（--book 传「来源/书」两段，如 hp/book1）：
    python3 tools/build_data.py --raw data/hp/book1/raw/chapter1.json \
        --book hp/book1 --ch 1 --index data/hp/book1/index.json \
        --audio audio/hp/book1/ch01.mp3 --title "Chapter 1"

    # 一次给一整本书（文件名按 chapterN.json 排）：
    python3 tools/build_data.py --raw-dir data/hp/book1/raw --book hp/book1 \
        --index data/hp/book1/index.json --audio-dir audio/hp/book1

    # 只想要句子文件、不动 index.json：
    python3 tools/build_data.py --raw ... --book hp/book1 --ch 1 --no-index
"""
import argparse
import json
import os
import re
import subprocess
import sys

# ---------- 时间戳 ----------
TS_RE = re.compile(r"(\d+):(\d+):(\d+(?:\.\d+)?)|(\d+):(\d+(?:\.\d+)?)")


def parse_ts(s):
    """'00:11.340' / '01:02:03.400' / 11.34 → 秒（float）。"""
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    try:
        return float(s)
    except ValueError:
        pass
    parts = s.split(":")
    if len(parts) == 2:
        m, sec = parts
        return int(m) * 60 + float(sec)
    if len(parts) == 3:
        h, m, sec = parts
        return int(h) * 3600 + int(m) * 60 + float(sec)
    raise ValueError("看不懂的时间戳：%r" % s)


# ---------- 读转写 ----------
def load_raw(path):
    """统一成 [{start, end, text}]。"""
    raw = json.load(open(path, encoding="utf-8"))
    items = raw.get("segments") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise SystemExit("%s 里没有 segments 列表" % path)
    out = []
    for it in items:
        text = (it.get("text") or "").strip()
        if not text:
            continue
        if "timestamp" in it:                       # 1) "00:11.340-00:11.820"
            a, b = str(it["timestamp"]).split("-")[:2]
            start, end = parse_ts(a), parse_ts(b)
        else:                                       # 2) start/end 字段
            start, end = parse_ts(it.get("start", 0)), parse_ts(it.get("end", 0))
        if end < start:
            start, end = end, start
        out.append({"start": start, "end": end, "text": text})
    return out


# ---------- 碎片 → 整句 ----------
# 这些词结尾的句号不是句末（Mr. / Mrs. / Dr. / No. / 缩写词），继续往后粘
ABBR = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "prof", "capt", "col", "gen",
    "rev", "hon", "no", "vs", "etc", "inc", "ltd", "co",
}
# 句末标点是这些符号（含引号收尾）就算一句说完了
END = '.!?"”’。！？'


def ends_sentence(text, next_text=""):
    t = text.rstrip()
    if not t:
        return False
    # 去掉收尾的引号/括号再看最后一个实心字符
    core = t.rstrip('"”’)\'」』')
    if not core:
        return False
    if core[-1] not in END:
        return False
    if core[-1] in '"?!”’。！？' and core[:-1].endswith('.'):
        pass
    # 以缩写词结尾：不算句末（只看最后一个词，不看整句）
    m = re.search(r"([A-Za-z][A-Za-z.\-]*)\s*$", core)
    word = m.group(1).rstrip('.').lower() if m else ''
    if core.endswith('.') and word in ABBR:
        return False
    # 单个大写字母 + 点（"J."）多半是人名缩写
    if core.endswith('.') and len(word) == 1 and core.rstrip('.').endswith(m.group(1) if m else ''):
        return False
    # 数字的小数点（"4." 后面紧跟数字）—— 交给下一块判断
    if core.endswith('.') and re.search(r"\d+\.$", core) and next_text[:1].isdigit():
        return False
    return True


def merge(items, gap_break=1.5):
    """把碎片粘成句子。返回 [{start, end, text, src}]。

    gap_break：两块之间静默超过这么多秒，即使没标点也强行断开。
    这样「读完了但转写漏了句号」不会把两句粘成一句。
    """
    sents = []
    buf = None

    def flush():
        nonlocal buf
        if buf and buf["text"].strip():
            sents.append(buf)
        buf = None

    for i, it in enumerate(items):
        nxt = items[i + 1]["text"] if i + 1 < len(items) else ""
        if buf is None:
            buf = {"start": it["start"], "end": it["end"], "text": it["text"], "src": [i]}
        else:
            buf["text"] = buf["text"] + " " + it["text"]
            buf["end"] = it["end"]
            buf["src"].append(i)
        if ends_sentence(buf["text"], nxt):
            flush()
        elif i + 1 < len(items) and (items[i + 1]["start"] - it["end"]) >= gap_break:
            flush()
    flush()

    # 收拾一下空白、去掉首尾多余空格
    for s in sents:
        s["text"] = re.sub(r"\s+", " ", s["text"]).strip()
    return sents


# ---------- 音频时长 ----------
def probe_duration(path):
    """用 ffmpeg / ffprobe 探时长；都没有就返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    for exe, args in (
        ("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv:p=0", path]),
        ("ffmpeg", ["-i", path, "-f", "null", "-"]),
    ):
        try:
            p = subprocess.run([exe] + args, capture_output=True, text=True)
            text = (p.stdout + p.stderr)
            if exe == "ffprobe" and p.returncode == 0:
                return round(float(text.strip()), 2)
            m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", text)
            if m:
                h, mi, se = m.groups()
                return round(int(h) * 3600 + int(mi) * 60 + float(se), 2)
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return None


# ---------- 写文件 ----------
def write_sentences(out_path, book, ch, title, audio_rel, sents, duration, lead_ms, source):
    doc = {
        "meta": {
            "book": book,
            "chapter": ch,
            "title": title,
            "audio": audio_rel,
            "duration": duration,
            "leadMs": lead_ms,
            "source": source,
        },
        "segments": [
            {"id": i, "start": round(s["start"], 2), "end": round(s["end"], 2),
             "text": s["text"], "src": s["src"]}
            for i, s in enumerate(sents)
        ],
    }
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc


def upsert_index(index_path, entry, book_id, book_title, lead_ms):
    if os.path.isfile(index_path):
        idx = json.load(open(index_path, encoding="utf-8"))
    else:
        idx = {"book": book_id, "title": book_title, "leadMs": lead_ms, "chapters": []}
    idx.setdefault("chapters", [])
    idx["book"] = idx.get("book") or book_id
    idx["title"] = idx.get("title") or book_title
    idx["leadMs"] = idx.get("leadMs", lead_ms)
    chapters = [c for c in idx["chapters"] if c.get("chapter") != entry["chapter"]]
    chapters.append(entry)
    idx["chapters"] = sorted(chapters, key=lambda c: c["chapter"])
    os.makedirs(os.path.dirname(index_path) or ".", exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    return idx


def build_one(raw_path, book, ch, audio, audio_dir, title, index_path, lead_ms, gap, source, write_index, duration=None):
    items = load_raw(raw_path)
    sents = merge(items, gap_break=gap)
    if audio_dir:
        audio_rel = "audio/%s/ch%02d.mp3" % (book, int(ch))
        audio_abs = os.path.join(audio_dir, "ch%02d.mp3" % int(ch))
        if not os.path.isfile(audio_abs):
            audio_rel = audio or audio_rel
            audio_abs = audio
    else:
        audio_rel = audio or ""
        audio_abs = audio

    duration = duration or probe_duration(audio_abs) or round(sents[-1]["end"], 2) + 1.0
    out_rel = "data/%s/ch%02d.sentences.json" % (book, int(ch))
    out_path = out_rel
    write_sentences(out_path, book, int(ch), title, audio_rel, sents, duration, lead_ms, source)

    entry = {
        "chapter": int(ch),
        "title": title,
        "audio": audio_rel,
        "data": out_rel,
        "duration": duration,
        "count": len(sents),
    }
    if write_index:
        upsert_index(index_path, entry, book, title, lead_ms)
    return entry, sents


def main():
    ap = argparse.ArgumentParser(description="转写 → 句子文件 + index.json")
    ap.add_argument("--raw", help="一章的转写 JSON")
    ap.add_argument("--raw-dir", help="一整本书的转写目录（chapter1.json, chapter2.json, ...）")
    ap.add_argument("--book", required=True, help="来源/书目录，两段，如 hp/book1")
    ap.add_argument("--ch", type=int, help="章号（单文件模式必填）")
    ap.add_argument("--title", default="", help="章节标题")
    ap.add_argument("--audio", default="", help="这一章的 mp3 相对路径，如 audio/hp/book1/ch01.mp3")
    ap.add_argument("--audio-dir", default="", help="整本书模式下的音频目录，按 chNN.mp3 命名")
    ap.add_argument("--index", default="", help="这套内容的 index.json 路径（--no-index 时可省）")
    ap.add_argument("--no-index", action="store_true", help="只写句子文件，不动 index.json")
    ap.add_argument("--lead-ms", type=int, default=500, help="文字领先声音的毫秒数，默认 500")
    ap.add_argument("--gap", type=float, default=1.5, help="静默超过几秒才强行断句，默认 1.5")
    ap.add_argument("--duration", type=float, help="这一章的音频时长（秒）；探不到音频时手填")
    args = ap.parse_args()

    if not args.raw and not args.raw_dir:
        sys.exit("需要 --raw 或 --raw-dir")
    if args.raw and not args.ch:
        sys.exit("给了 --raw 就得给 --ch")
    if not args.no_index and not args.index:
        sys.exit("写 index 需要 --index data/<source>/<book>/index.json（或加 --no-index）")

    source = "raw transcript → sentences rebuilt by tools/build_data.py"

    if args.raw:
        entry, sents = build_one(args.raw, args.book, args.ch, args.audio, args.audio_dir,
                                 args.title, args.index, args.lead_ms, args.gap, source,
                                 not args.no_index, args.duration)
        print("ch%02d  %d 句  %.1fs  → %s" % (entry["chapter"], entry["count"], entry["duration"], entry["data"]))
        return

    files = sorted(re.findall(r"chapter(\d+)\.json$", " ".join(os.listdir(args.raw_dir))),
                   key=lambda n: int(n))
    if not files:
        sys.exit("%s 里没找到 chapterN.json" % args.raw_dir)
    for n in files:
        raw_path = os.path.join(args.raw_dir, "chapter%d.json" % int(n))
        entry, sents = build_one(raw_path, args.book, n, "", args.audio_dir, args.title or "",
                                 args.index, args.lead_ms, args.gap, source, not args.no_index)
        print("ch%02d  %d 句  %.1fs  → %s" % (entry["chapter"], entry["count"], entry["duration"], entry["data"]))


if __name__ == "__main__":
    main()
