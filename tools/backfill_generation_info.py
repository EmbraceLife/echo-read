#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给每一章补写「生成信息」：MP3 + 文稿/时间轴是谁生成的、估算花了多少钱。

数据来源有两块：
  1. 章节自己的 meta（tools/paste_tts.py 写入的 tts_engine / tts_model / source）
  2. data/usage/YYYY-MM-DD.jsonl（本地估算账本里的 tts / normalize 记录）

脚本只处理「能确认是 TTS 生成」的章节（粘贴生成、复习卡）；旧的 whisper /
原始转写章节保持原样，前端会显示「生成模型未记录」。可重复运行，结果不变。

用法：
    python3 tools/backfill_generation_info.py            # 写入
    python3 tools/backfill_generation_info.py --dry-run  # 只看会改哪些章
"""
import argparse
import collections
import glob
import json
import os


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _sum_cost(recs):
    total = 0.0
    seen = False
    for r in recs:
        c = _num(r.get("cost_cny"))
        if c is not None:
            total += c
            seen = True
    return round(total, 6) if seen else None


def _sum_tokens(recs):
    out = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for r in recs:
        out["input_tokens"] += int(r.get("prompt_tokens") or 0)
        out["output_tokens"] += int(r.get("completion_tokens") or 0)
        out["total_tokens"] += int(r.get("total_tokens") or 0)
    return out


def _model_label(recs, fallback=""):
    for r in reversed(recs or []):
        if r.get("model_label"):
            return r["model_label"]
    for r in reversed(recs or []):
        if r.get("model"):
            return r["model"]
    return fallback


def _infer_engine(meta):
    eng = (meta.get("tts_engine") or "").strip().lower()
    if eng in ("qwen", "edge"):
        return eng
    source = str(meta.get("source") or "")
    low = source.lower()
    if "qwen" in low:
        return "qwen"
    if "edge tts" in low or "edge-tts" in low:
        return "edge"
    return ""


def load_usage(root):
    grouped = collections.defaultdict(lambda: {"tts": [], "normalize": []})
    for path in sorted(glob.glob(os.path.join(root, "data", "usage", "*.jsonl"))):
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(r, dict) or not r.get("ok", True):
                        continue
                    purpose = r.get("purpose")
                    if purpose not in ("tts", "normalize"):
                        continue
                    book = r.get("book")
                    if not book or "/" not in str(book):
                        continue
                    ch = int(r.get("chapter") or 1)
                    grouped[(book, ch)][purpose].append(r)
        except Exception:
            continue
    return grouped


def build_generation(meta, recs, engine):
    source = str(meta.get("source") or "").strip()
    usage = recs or {}

    if engine == "edge":
        tts = {
            "engine": "edge",
            "model": meta.get("tts_model") or "edge-tts",
            "label": "Edge TTS",
            "free": True,
            "cost_cny": 0.0,
            "cost_source": "free",
        }
    else:
        tts_recs = usage.get("tts") or []
        cost = _sum_cost(tts_recs)
        tts = {
            "engine": "qwen",
            "model": meta.get("tts_model") or "qwen-audio-3.1-tts-flash",
            "label": meta.get("tts_model_label") or "Qwen 3.1 TTS Flash",
            "free": False,
            "cost_cny": cost,
            "cost_source": "estimated" if cost is not None else "unknown",
        }
        if tts_recs:
            u = _sum_tokens(tts_recs)
            u["requests"] = len(tts_recs)
            tts["usage"] = u

    gen = {
        "v": 1,
        "tts": tts,
        "cost_kind": "estimated",
        "source": source,
    }

    if engine == "qwen":
        fb = [r for r in (usage.get("tts") or []) if r.get("fallback_from") == "edge"]
        if fb:
            gen["fallback_from"] = "edge"
            for r in reversed(fb):
                reason = str(r.get("fallback_reason") or "").strip()
                if reason:
                    gen["fallback_reason"] = reason[:300]
                    break

    norm_recs = usage.get("normalize") or []
    if norm_recs:
        norm_cost = _sum_cost(norm_recs)
        gen["normalize"] = {
            "model": norm_recs[-1].get("model") or "",
            "label": _model_label(norm_recs, norm_recs[-1].get("model") or "格式整理模型"),
            "cost_cny": norm_cost if norm_cost is not None else 0.0,
            "cost_source": "estimated",
            "usage": dict(_sum_tokens(norm_recs), requests=len(norm_recs)),
        }

    # 合计：配音与整理都明确时才算得出来；Qwen 没留下账本记录就保持未知。
    if tts["cost_cny"] is None:
        gen["total_cost_cny"] = None
    else:
        total = float(tts["cost_cny"])
        if gen.get("normalize"):
            total += float(gen["normalize"].get("cost_cny") or 0.0)
        gen["total_cost_cny"] = round(total, 6)

    # 已扣款与否不写死：本地账本只是按标价估算，免费额度内阿里云账单可能是 0。
    gen["billing_note"] = "本地按标价估算，不是阿里云实际扣款；免费额度内实际账单可能为 ¥0，以阿里云账单为准。"
    return gen


def write_json_atomic(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def run(root, dry_run=False):
    usage = load_usage(root)
    changed = []
    index_paths = sorted(glob.glob(os.path.join(root, "data", "*", "*", "index.json")))
    for index_path in index_paths:
        try:
            with open(index_path, encoding="utf-8") as fh:
                idx = json.load(fh)
        except Exception:
            continue
        if not isinstance(idx, dict):
            continue
        book = idx.get("book") or os.path.relpath(os.path.dirname(index_path), os.path.join(root, "data"))
        chapters = idx.get("chapters") or []
        idx_changed = False
        for ch in chapters:
            data_rel = ch.get("data") or ""
            data_path = os.path.join(root, data_rel)
            if not data_rel or not os.path.isfile(data_path):
                continue
            try:
                with open(data_path, encoding="utf-8") as fh:
                    doc = json.load(fh)
            except Exception:
                continue
            meta = doc.get("meta") or {}
            engine = _infer_engine(meta)
            if not engine:
                continue
            ch_no = int(ch.get("chapter") or meta.get("chapter") or 1)
            gen = build_generation(meta, usage.get((book, ch_no), {}), engine)
            if meta.get("generation") != gen:
                meta["generation"] = gen
                doc["meta"] = meta
                if not dry_run:
                    write_json_atomic(data_path, doc)
                changed.append((book, ch_no, data_path))
            if ch.get("generation") != gen:
                ch["generation"] = gen
                idx_changed = True
        if idx_changed:
            if not dry_run:
                idx["chapters"] = chapters
                write_json_atomic(index_path, idx)
    for book, ch_no, path in changed:
        print("更新 %s 第 %d 章：%s" % (book, ch_no, path))
    print("共更新 %d 章%s" % (len(changed), "（dry-run，未写入）" if dry_run else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    run(os.path.abspath(args.root), args.dry_run)


if __name__ == "__main__":
    main()