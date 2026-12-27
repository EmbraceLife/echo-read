#!/usr/bin/env python3
"""粘贴生成：把一段文字用 Edge TTS 变成「MP3 + 句级时间轴」。

由 serve.py 的 POST /api/paste 通过子进程调用（跑在装了 edge-tts 的 py312 环境里）。
读 stdin 的 UTF-8 原文，成功时在 stdout 打一行 JSON：

    {"ok": true, "book": "drafts/<slug>", "title": "...", "count": 12,
     "duration": 83.2, "audio": "audio/drafts/<slug>.mp3"}

失败时也打 JSON（{"ok": false, "error": "..."}）并以非 0 退出。
为什么用 SentenceBoundary 而不是转写：
  - edge-tts 的 SentenceBoundary 事件本身就带每句的原文、起止时间（offset/duration
    单位是 100 纳秒，除 1e7 得秒），跟 MP3 是同一次合成出来的，不用再跑 Whisper，
    也不会听错词。
  - 需要联网（连微软的朗读服务）；本机只是跑 edge-tts 客户端，免费、不要 API key。
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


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
    return "合成失败：%s" % brief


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="EchoRead 根目录（serve.py 的 ROOT）")
    ap.add_argument("--slug", required=True, help="草稿 id，例如 20261226-183512（纯小写字母数字和连字符）")
    ap.add_argument("--title", default="", help="标题；留空就用第一行文字")
    ap.add_argument("--voice", default="auto", help="Edge TTS 音色名，或 auto")
    ap.add_argument("--rate", type=float, default=1.0, help="语速倍数，1.0 正常")
    args = ap.parse_args()

    try:
        out = {"ok": False}
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        text = clean_markdown(raw)
        if not text.strip():
            out["error"] = "粘贴的文字清洗后是空的，没有可朗读的内容。"
            print(json.dumps(out, ensure_ascii=False))
            return 2
        if len(text) > 20000:
            out["error"] = "文字太长了（清洗后 %d 字，上限约 2 万字），请分两段粘贴。" % len(text)
            print(json.dumps(out, ensure_ascii=False))
            return 2
        slug = re.sub(r"[^a-z0-9_-]", "", args.slug.lower())
        if not slug:
            out["error"] = "内部错误：草稿编号不合法。"
            print(json.dumps(out, ensure_ascii=False))
            return 2
        title = re.sub(r"\s+", " ", args.title or "").strip()
        if not title:
            first = next((ln.strip() for ln in text.split("\n") if ln.strip()), "粘贴朗读")
            title = first[:28] + ("…" if len(first) > 28 else "")
        voice = pick_voice(text, args.voice)
        rate_s = edge_rate(args.rate)

        try:
            audio, sents = asyncio.run(synth(text, voice, rate_s))
        except ModuleNotFoundError as e:
            out["error"] = "这台电脑的 Python 环境里没装 edge-tts（%s）。需要用装了 edge-tts 的 py312 解释器运行。" % e
            print(json.dumps(out, ensure_ascii=False))
            return 3
        except Exception as e:
            out["error"] = friendly_error(e)
            print(json.dumps(out, ensure_ascii=False))
            return 3
        if not audio:
            out["error"] = "Edge TTS 没有返回音频，请再试一次。"
            print(json.dumps(out, ensure_ascii=False))
            return 3
        if not sents:
            out["error"] = "Edge TTS 没有返回句级时间戳，请再试一次。"
            print(json.dumps(out, ensure_ascii=False))
            return 3

        root = os.path.abspath(args.root)
        book_id = "drafts/" + slug
        audio_rel = "audio/drafts/%s.mp3" % slug
        audio_abs = os.path.join(root, "audio", "drafts", slug + ".mp3")
        data_dir = os.path.join(root, "data", "drafts", slug)
        write_atomic(audio_abs, audio)

        try:
            from build_data import probe_duration
            duration = probe_duration(audio_abs)
        except Exception:
            duration = None
        if not duration or duration <= 0:
            duration = round(sents[-1]["end"] + 0.2, 2)
        sents = normalize_sentences(sents, duration)

        sentences = {
            "meta": {
                "book": book_id,
                "chapter": 1,
                "title": title,
                "audio": audio_rel,
                "duration": duration,
                "leadMs": 500,
                "source": "Edge TTS · 粘贴生成（SentenceBoundary 时间戳）",
            },
            "segments": [
                {"id": i, "start": s["start"], "end": s["end"], "text": s["text"], "src": [i]}
                for i, s in enumerate(sents)
            ],
        }
        index = {
            "book": book_id,
            "title": title,
            "leadMs": 500,
            "chapters": [{
                "chapter": 1,
                "title": title,
                "audio": audio_rel,
                "data": "data/drafts/%s/ch01.sentences.json" % slug,
                "duration": duration,
                "count": len(sents),
            }],
        }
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
            "voice": voice,
        }
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": "内部错误：%s" % e}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
