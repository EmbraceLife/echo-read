#!/usr/bin/env python3
"""EchoRead（回声阅读）的本地静态服务（只为这个 App 服务，不做通用工具）。

和 `python3 -m http.server` 的差别有三点，每一点都是这个 App 真正需要的：

  1. **支持 Range / 206**。点第 300 句要 seek 到 20 分钟处，浏览器会发
     `Range: bytes=12000000-`。python 自带的 http.server 不懂这个，只能先把
     整段 30MB 的 mp3 发完，浏览器才能跳 —— 跳句会有明显卡顿。
  2. **Cache-Control: no-store**。改完 css / js 刷新立刻生效，不用清缓存。
  3. **补齐 MIME**。.mp3 要按 audio/mpeg 发，.json 要按 application/json 发。

用法：
    python3 serve.py 8793 .          # 只给本机用（绑 127.0.0.1）
    LAN=1 python3 serve.py 8793 .    # 给同一个 Wi-Fi 下的手机 / pad 用（绑 0.0.0.0）
    python3 serve.py 8793 ~/Desktop/bpl_web_apps/echo_read
"""
import os
import re
import sys
import json
import shutil
import subprocess
import time
import mimetypes
import threading
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs
from urllib.request import Request as UrlRequest, urlopen as urlopen_req
from urllib.error import HTTPError as UrlHTTPError
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/png", ".png")

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8793
ROOT = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.getcwd()

# 默认只听本机；LAN=1 时同时听局域网，手机、pad 才连得进来。
HOST = "0.0.0.0" if os.environ.get("LAN") == "1" else "127.0.0.1"


def lan_ip():
    """问系统要一个本机在局域网里的地址，不发任何数据。"""
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None

CHUNK = 64 * 1024
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# ---------- 粘贴生成（Edge TTS / Qwen 3.1 TTS Flash → MP3 + 句级时间轴） ----------
# Edge TTS 的 Python 包装在 voice_sprout 用过的 py312 环境里；EchoRead 自己的
# 服务进程只依赖标准库，所以合成用子进程跑 tools/paste_tts.py 完成。
PASTE_PY_DEFAULT = "/Users/Natsume/mambaforge/envs/py312/bin/python3"
PASTE_EDGE_VOICES = {
    "auto",
    "zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural",
    "en-US-AriaNeural", "en-US-GuyNeural", "en-US-EmmaNeural",
}
PASTE_QWEN_VOICES = {
    "longyan_v3.1", "yeqinghe_v3.1", "longze_v3.1", "longanlang_v3.1",
    "Ava_v3.1", "Brian_v3.1",
}
PASTE_VOICES = PASTE_EDGE_VOICES | PASTE_QWEN_VOICES
PASTE_ENGINES = {"auto", "edge", "qwen"}
PASTE_MAX_CHARS = 200000         # 清洗前上限（约 12 万 token，覆盖 5 万～10 万 token 材料）
PASTE_TIMEOUT = 3600             # 秒；超长文本联网合成最多等 60 分钟
# 粘贴落盘的收藏夹：drafts=临时草稿；review_cards=长期收集的复习卡；lm_eval=Argument Lens 送来的「模型测评」朗读稿
PASTE_COLLECTIONS = {
    "drafts": {"title": "我的粘贴", "noun": "草稿"},
    "review_cards": {"title": "复习卡", "noun": "复习卡"},
    "lm_eval": {"title": "模型测评", "noun": "模型测评"},
    "butler_hardware": {"title": "管家硬件", "noun": "资料"},
}
# 删空后仍保留来源入口的收藏夹（长期固定文件夹）
PASTE_KEEP_WHEN_EMPTY = {"review_cards", "lm_eval", "butler_hardware"}
QWEN_TTS_MODEL = "qwen-audio-3.1-tts-flash"
QWEN_TTS_LABEL = "Qwen 3.1 TTS Flash"
QWEN_TTS_PRICING = {"input": 1.5, "output": 12.0}   # 元 / 百万 token，北京地域

# ---------- 自动分节（多模型自动切换 + 用量/费用账本 → 本章问答目录） ----------
# Key 只存本机 data/llm_config.json（权限 600，不进公开仓库 / 不同步）；与健康管家互不影响。
# 模型调用记录只存本机 data/usage/YYYY-MM-DD.jsonl，同样不进公开仓库。
LLM_CONFIG_PATH = os.path.join(ROOT, "data", "llm_config.json")
USAGE_DIR = os.path.join(ROOT, "data", "usage")
USAGE_LOCK = threading.Lock()
BJ_TZ = timezone(timedelta(hours=8))

# 服务商与模型预设：价格一律是「元 / 百万 token」。
# 默认主模型是最便宜的 qwen3.7-flash；失败时按 LLM_PRIORITY 顺序换下一个有 Key 的模型。
LLM_PROVIDERS = {
    "bailian": {
        "label": "阿里云百炼",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "env_keys": ("DASHSCOPE_API_KEY",),
        "models": {
            "qwen3.7-flash": {
                "label": "通义千问 3.7 Flash",
                "pricing_tiers": [
                    {"max_input": 32000, "pricing": {"cache_hit": 0.04, "cache_miss": 0.2, "output": 0.8}},
                    {"max_input": 256000, "pricing": {"cache_hit": 0.12, "cache_miss": 0.6, "output": 2.4}},
                    {"max_input": 1000000, "pricing": {"cache_hit": 0.24, "cache_miss": 1.2, "output": 4.8}},
                ],
                "max_tokens": 2500,
                "qwen_thinking": False,
            },
            "qwen3.8-flash": {
                "label": "通义千问 3.8 Flash",
                "pricing": {"cache_hit": 0.1, "cache_miss": 0.8, "output": 2.7},
                "max_tokens": 3000,
                "qwen_thinking": False,
            },
            "ZHIPU/GLM-5.3-Flash": {
                "label": "GLM-5.3-Flash（百炼）",
                "pricing": {"cache_hit": 0.23, "cache_miss": 0.8, "output": 2.8},
                "max_tokens": 4096,
            },
        },
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "env_keys": ("DEEPSEEK_API_KEY",),
        "models": {
            "deepseek-flash": {
                "label": "DeepSeek 4.1 Flash",
                "pricing": {"cache_hit": 0.04, "cache_miss": 2.0, "output": 8.0},
                "peak": "deepseek",
                "max_tokens": 2500,
                "deepseek_thinking": False,
            },
        },
    },
    "mimo": {
        "label": "小米 MiMo",
        "base_url": "https://api.xiaomimimo.com/v1",
        "env_keys": ("MIMO_API_KEY", "XIAOMI_MIMO_API_KEY"),
        "models": {
            "mimo-v2.6-flash": {
                "label": "MiMo 2.6 Flash",
                "pricing": {"cache_hit": 0.02, "cache_miss": 1.0, "output": 2.0},
                "max_tokens": 4096,
                "mimo_thinking": False,
            },
        },
    },
}

LLM_PRIORITY = [
    ("bailian", "qwen3.7-flash"),
    ("bailian", "qwen3.8-flash"),
    ("bailian", "ZHIPU/GLM-5.3-Flash"),
    ("mimo", "mimo-v2.6-flash"),
    ("deepseek", "deepseek-flash"),
]

LLM_DEFAULTS = {
    "active": {"provider": "bailian", "model": "qwen3.7-flash"},
    "auto_fallback": True,
}

AUTO_SECTIONS_SYSTEM = """你是朗读文章的目录编辑。用户会给出带句子编号的全文，请按内容把全文分成若干小节，给每节起一个简短、具体、适合点击跳转的中文标题。

只输出一个 JSON 对象，格式严格为：
{"sections":[{"title":"小节标题","start":1},{"title":"下一节标题","start":23}]}

规则：
1. start 是这一节第一句的编号，从 1 开始；必须是从小到大的整数。
2. 第一节的 start 必须是 1；每一节一直读到下一节 start 的前一句；最后一节覆盖到全文最后一句。所以只需要给每节的 start，不要给 end。
3. 每节包含连续的一段句子，不重叠、不遗漏；按内容语义换节，不要在半句话中间切。
4. 节数按篇幅决定：很短的文章 1 到 3 节；中等长度 3 到 8 节；长文章 8 到 15 节。每节尽量 5 到 40 句，避免只有一句的碎片。
5. 标题不超过 18 个汉字，不要加序号，不要写“第一部分”这种空话，要能概括这一节讲了什么。
6. 不要输出 Markdown、代码围栏、解释文字，只输出 JSON。"""

PASTE_NORMALIZE_TEXT_SYSTEM = """你是朗读稿编辑。用户会粘贴各种格式的原始内容（Markdown、表格、笔记、聊天记录、摘录、已有讲稿等），请整理成可以直接用于 TTS 朗读和屏幕阅读的纯文本，并只输出一个 JSON 对象。

输出格式严格为：
{"title":"不超过28字的标题","text":"整理后的完整朗读文本"}

整理规则：
1. 尽量完整保留原意、事实、数字、专有名词、命令和路径，不删减关键信息，不编造；去掉与正文无关的寒暄、元信息和“以下是整理后的文本”之类的话。
2. text 的第一行固定写「标题：<title>」，空一行后开始正文；title 不带「标题：」前缀。
3. 全文分成适合朗读的短段落：一个意思一段，每段 1 到 4 句，句子完整、口语顺、中文标点齐全。去掉 Markdown 标题符号、代码围栏、表格竖线、列表符号、星号、反引号、HTML 实体（如 &#32;）、转义符和「---」分隔线。
4. 原文的表格改写成连贯的句子；项目符号改写成「第一，……」「第二，……」或自然段落；命令、代码和路径每行独立成行、原样保留，不翻译命令，不改动拼写。
5. 保留原文的小节结构：每个小节开头用一句简短的独立标题句标明主题（如「第一问：……」「一、……」），标题句不超过 24 字、不加 Markdown 井号；小节内不要重复同一标题。
6. 乱序、重复、口语赘词或格式混乱的内容，按逻辑整理成顺序清晰的朗读稿；不确定的内容保持原样，不要猜。
7. 不要输出 Markdown、代码围栏、解释或前后寒暄，只输出 JSON。"""

PASTE_NORMALIZE_CARDS_SYSTEM = """你是 Anki 问答卡片编辑。用户会粘贴各种格式的原始内容（问答清单、Markdown、Anki 导出、笔记、表格、讲义、聊天记录、大纲等），请整理成一张张独立、可朗读、可复习的问答卡片，并只输出一个 JSON 对象。

输出格式严格为：
{"title":"不超过28字的标题","cards":[{"q":"问题","a":"答案"}]}

整理规则：
1. 识别原文中所有独立的问题和答案对，包括 Q/A、问/答、正面/背面、Front/Back、Markdown 标题加正文、加粗问题、表格、笔记和讲义。**原文已经是问答或 Anki 卡片（尤其是带「一句话回答」和多段解释的长卡）时，必须逐张原样保留：一个原有问题就对应一张卡，不许合并、遗漏、改写、压缩、概括、删减解释，也不许把一张长卡拆成多张。只清洗格式标记，把这张卡答案里的所有段落、小标题文字、例子、数字和收尾总结全部放进同一个 a 字段，段落之间用换行分隔。原文答案有多长就保留多长，绝对不要因为答案长就缩成一两句。**
2. 只有原文不是显式问答时，才按可考核的知识点拆卡：问题要具体、单一；答案要完整准确、适合朗读，原文里的解释、例子和数字都要保留；复杂答案可以多段，不要丢细节。
3. 问题不要用「请解释……」「谈谈……」这类空泛开放题；一张卡只问一件事，不要在问题里直接泄露答案。原文已有的问题不要改写。
4. 清洗每张卡的 q 和 a：只去掉 Markdown 星号、代码围栏、表格竖线、反引号、转义符、HTML 实体、标题井号，以及「问：」「答：」「Q:」「A:」「问题：」「答案：」「正面：」「一句话回答：」等标签前缀；保留数字、专有名词、命令、路径和必要代码，也保留答案内部的小标题文字（去掉前后的星号即可）。q 压成一行，a 必须保留原文段落换行。
5. 每张卡必须有非空答案，不能写「略」「见原文」；答案不确定时保持原文表述，不要补猜。
6. 卡片数量按原文决定：原文本来就是 80 张卡就输出 80 张，原文不是问答才按知识点拆；同一句话不要重复拆成多张。
7. 不要输出 Markdown、代码围栏、解释或前后寒暄，只输出 JSON。"""

# 粘贴生成里的「AI 自动整理」：超长原文按小块分别整理再合并，避免单次输出被截断。
PASTE_NORM_CHUNK_CHARS = 24000
PASTE_NORM_MAX_TOKENS = 24000
PASTE_NORM_TIMEOUT = 300


def _clean_norm_title(raw, fallback=""):
    t = re.sub(r"\s+", " ", str(raw or "")).strip()
    t = re.sub(r"^#{1,6}\s+", "", t)
    t = re.sub(r"^标题\s*[：:]\s*", "", t)
    t = t.strip("「」\"'“” ")
    if not t:
        t = str(fallback or "").strip()
    if not t:
        return ""
    return t[:28] + ("…" if len(t) > 28 else "")


def _clean_norm_field(raw, is_question=False):
    t = str(raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    t = re.sub(r"^\s*```[^\n]*\n?", "", t)
    t = re.sub(r"\n?```\s*$", "", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("**", "").replace("__", "").replace("~~", "").replace("`", "")
    t = t.replace("&#32;", " ").replace("&nbsp;", " ")
    if is_question:
        t = re.sub(r"^(?:问(?:题)?|Q(?:uestion)?|正面|Front)\s*\d*\s*[：:]\s*", "", t, flags=re.I)
        return re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:答(?:案)?|A(?:nswer)?|背面|Back)\s*\d*\s*[：:]\s*", "", t, count=1, flags=re.I)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.split("\n")]
    t = "\n".join(ln for ln in lines if ln)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _normalize_paste_obj(obj, mode, title_hint=""):
    """校验并规整整理模型的 JSON；返回 {title, text, cards?}。"""
    if not isinstance(obj, dict):
        raise ValueError("返回内容不是 JSON 对象")
    if mode == "cards":
        raw_cards = obj.get("cards")
        if not isinstance(raw_cards, list) or not raw_cards:
            raise ValueError("返回的 JSON 里没有 cards")
        cards, seen = [], {}
        for x in raw_cards:
            if not isinstance(x, dict):
                continue
            q = _clean_norm_field(x.get("q", x.get("question")), is_question=True)
            a = _clean_norm_field(x.get("a", x.get("answer")), is_question=False)
            if not q or not a or q in seen:
                continue
            seen[q] = 1
            cards.append({"q": q, "a": a})
        if not cards:
            raise ValueError("没有整理出有效的问答卡片")
        title = _clean_norm_title(title_hint or obj.get("title") or cards[0]["q"])
        text = "\n\n".join("问题：%s\n答案：%s" % (c["q"], c["a"]) for c in cards)
        return {"title": title, "text": text, "cards": cards}

    text = str(obj.get("text") or obj.get("content") or "").strip()
    if not text:
        raise ValueError("返回的 text 是空的")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"^\s*```(?:markdown|md|text)?\s*\n", "", text, flags=re.I)
    text = re.sub(r"\n\s*```\s*$", "", text)
    lines = text.split("\n")
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first_idx is None:
        raise ValueError("返回的 text 是空的")
    title = _clean_norm_title(obj.get("title") or "", "")
    hint_title = _clean_norm_title(title_hint, "") if title_hint else ""
    if hint_title:
        title = hint_title
    m = re.match(r"^\s*(?:#{1,6}\s+|标题\s*[：:]\s*)(.+?)\s*$", lines[first_idx])
    if m:
        tline = _clean_norm_title(m.group(1), "")
        if not title:
            title = hint_title or tline or "未命名"
        lines[first_idx] = "标题：" + title
    else:
        if not title:
            title = hint_title or _clean_norm_title(lines[first_idx], "") or "未命名"
        lines.insert(first_idx, "标题：" + title)
        lines.insert(first_idx + 1, "")
    text = "\n".join(lines).strip()
    text = re.sub(r"(?m)^\s*#{1,6}\s+", "", text)
    text = text.replace("**", "").replace("__", "").replace("~~", "").replace("`", "")
    text = text.replace("&#32;", " ").replace("&nbsp;", " ")
    text = re.sub(r"(?m)^\s*[-*+]\s+", "", text)
    text = re.sub(r"(?m)^\s*[-*_]{3,}\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {"title": title, "text": text}


def _normalize_messages(text, mode, title_hint):
    system = PASTE_NORMALIZE_CARDS_SYSTEM if mode == "cards" else PASTE_NORMALIZE_TEXT_SYSTEM
    user = ""
    if title_hint:
        user += "用户给的标题提示：%s\n\n" % title_hint
    user += "请整理下面这份原始内容：\n\n" + text
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _default_llm_config():
    return {
        "active": dict(LLM_DEFAULTS["active"]),
        "auto_fallback": True,
        "providers": {
            name: {"api_key": "", "base_url": p["base_url"], "workspace_id": ""}
            for name, p in LLM_PROVIDERS.items()
        },
    }


def _model_spec(provider, model):
    p = LLM_PROVIDERS.get(provider)
    if not isinstance(p, dict):
        return None
    m = (p.get("models") or {}).get(model)
    return m if isinstance(m, dict) else None


def _provider_label(provider):
    return (LLM_PROVIDERS.get(provider) or {}).get("label") or provider


def _model_label(provider, model):
    if provider == "bailian" and model == QWEN_TTS_MODEL:
        return QWEN_TTS_LABEL
    spec = _model_spec(provider, model) or {}
    return spec.get("label") or model


def _normalize_base_url(url, provider):
    url = str(url or "").strip().rstrip("/")
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return LLM_PROVIDERS[provider]["base_url"]


def load_llm_config():
    """读本机多服务商配置；兼容最早的 DeepSeek 单模型旧文件，缺的字段用默认值补齐。"""
    cfg = _default_llm_config()
    raw = {}
    try:
        with open(LLM_CONFIG_PATH, encoding="utf-8") as f:
            got = json.load(f)
        if isinstance(got, dict):
            raw = got
    except Exception:
        pass

    raw_prov = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
    legacy_ds_key = raw.get("deepseek_api_key") if isinstance(raw.get("deepseek_api_key"), str) else ""
    for name, pdefault in LLM_PROVIDERS.items():
        r = raw_prov.get(name) if isinstance(raw_prov.get(name), dict) else {}
        key = r.get("api_key") if isinstance(r.get("api_key"), str) else ""
        base = r.get("base_url") if isinstance(r.get("base_url"), str) else ""
        ws = r.get("workspace_id") if isinstance(r.get("workspace_id"), str) else ""
        if name == "deepseek":
            if not key and legacy_ds_key:
                key = legacy_ds_key
            if not base and isinstance(raw.get("base_url"), str):
                base = raw.get("base_url")
        cfg["providers"][name]["api_key"] = (key or "").strip()
        cfg["providers"][name]["base_url"] = _normalize_base_url(base, name)
        cfg["providers"][name]["workspace_id"] = (ws or "").strip()

    active = raw.get("active")
    if isinstance(active, dict) and _model_spec(active.get("provider"), active.get("model")):
        cfg["active"] = {"provider": active["provider"], "model": active["model"]}
    elif isinstance(active, str) and "/" in active:
        prov, model = active.split("/", 1)
        if _model_spec(prov, model):
            cfg["active"] = {"provider": prov, "model": model}
    elif isinstance(raw.get("model"), str) and _model_spec("deepseek", raw.get("model")):
        # 旧文件只有 DeepSeek 单模型：沿用原来的 DeepSeek 选择；全新配置则默认 qwen3.7-flash
        cfg["active"] = {"provider": "deepseek", "model": raw.get("model")}

    if isinstance(raw.get("auto_fallback"), bool):
        cfg["auto_fallback"] = raw["auto_fallback"]

    # 环境变量兜底（只在本地没存 Key 时生效）
    for name, p in LLM_PROVIDERS.items():
        if cfg["providers"][name]["api_key"]:
            continue
        for env_name in p.get("env_keys") or ():
            v = (os.environ.get(env_name) or "").strip()
            if v:
                cfg["providers"][name]["api_key"] = v
                break
    return cfg


def save_llm_config(cfg):
    """写本机配置（先临时文件再改名，权限 600）。"""
    os.makedirs(os.path.dirname(LLM_CONFIG_PATH), exist_ok=True)
    tmp = LLM_CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, LLM_CONFIG_PATH)


def _price_note(spec):
    if spec.get("pricing_tiers"):
        t0 = spec["pricing_tiers"][0]["pricing"]
        note = "输入 ¥%s / 输出 ¥%s，缓存命中 ¥%s（≤32K，元/百万 token，阶梯价）" % (
            t0.get("cache_miss"), t0.get("output"), t0.get("cache_hit"))
    else:
        pr = spec.get("pricing") or {}
        note = "输入 ¥%s / 输出 ¥%s，缓存命中 ¥%s（元/百万 token）" % (
            pr.get("cache_miss"), pr.get("output"), pr.get("cache_hit"))
    if spec.get("peak") == "deepseek":
        note += "；高峰价，空闲半价"
    return note


def llm_public(cfg):
    """给前端看的配置（不返回明文 Key）。"""
    models = []
    for prov, model in LLM_PRIORITY:
        spec = _model_spec(prov, model) or {}
        pc = (cfg.get("providers") or {}).get(prov) or {}
        key = (pc.get("api_key") or "").strip()
        models.append({
            "provider": prov,
            "provider_label": _provider_label(prov),
            "model": model,
            "label": _model_label(prov, model),
            "has_key": bool(key),
            "price_note": _price_note(spec),
            "active": bool((cfg.get("active") or {}).get("provider") == prov and (cfg.get("active") or {}).get("model") == model),
        })
    providers = {}
    for name, p in LLM_PROVIDERS.items():
        pc = (cfg.get("providers") or {}).get(name) or {}
        key = (pc.get("api_key") or "").strip()
        providers[name] = {
            "label": _provider_label(name),
            "base_url": pc.get("base_url") or p["base_url"],
            "has_key": bool(key),
            "key_hint": key[-4:] if len(key) >= 4 else "",
            "workspace_id": pc.get("workspace_id") or "",
            "has_workspace_id": bool((pc.get("workspace_id") or "").strip()),
        }
    act = cfg.get("active") or dict(LLM_DEFAULTS["active"])
    ap = act.get("provider")
    am = act.get("model")
    active_key = (((cfg.get("providers") or {}).get(ap) or {}).get("api_key") or "").strip()
    bailian_key = (((cfg.get("providers") or {}).get("bailian") or {}).get("api_key") or "").strip()
    bailian_ws = (((cfg.get("providers") or {}).get("bailian") or {}).get("workspace_id") or "").strip()
    return {
        "ok": True,
        "active": {"provider": ap, "model": am, "provider_label": _provider_label(ap), "label": _model_label(ap, am)},
        "auto_fallback": bool(cfg.get("auto_fallback", True)),
        "models": models,
        "providers": providers,
        "tts": {
            "qwen": {
                "label": QWEN_TTS_LABEL,
                "model": QWEN_TTS_MODEL,
                "has_key": bool(bailian_key),
                "has_workspace_id": bool(bailian_ws),
                "price_note": "输入 ¥%s / 输出 ¥%s（元/百万 token，北京地域；以控制台为准）" % (
                    QWEN_TTS_PRICING["input"], QWEN_TTS_PRICING["output"]),
            },
        },
        # 兼容旧字段：指向当前主模型
        "has_key": bool(active_key),
        "key_hint": active_key[-4:] if len(active_key) >= 4 else "",
        "model": am,
        "base_url": (((cfg.get("providers") or {}).get(ap) or {}).get("base_url") or ""),
    }


# ───────────────────────────── 模型用量与费用账本 ─────────────────────────────
def _bj_now():
    return datetime.now(BJ_TZ)


def _now_iso():
    return _bj_now().replace(microsecond=0).isoformat()


def _is_peak(kind, t=None):
    t = t or _bj_now()
    if kind == "deepseek":
        # 北京时间周一至周五 9:00-12:00、14:00-18:00（法定节假日未单独判断）
        return t.weekday() < 5 and ((9 <= t.hour < 12) or (14 <= t.hour < 18))
    return True


def _pricing_for(provider, model, prompt_tokens, t=None):
    if provider == "bailian" and model == QWEN_TTS_MODEL:
        return {"cache_hit": 0.0, "cache_miss": float(QWEN_TTS_PRICING["input"]),
                "output": float(QWEN_TTS_PRICING["output"])}
    spec = _model_spec(provider, model) or {}
    base = None
    if spec.get("pricing_tiers"):
        tiers = spec["pricing_tiers"]
        chosen = tiers[-1]
        for tier in tiers:
            if prompt_tokens <= tier.get("max_input", 0):
                chosen = tier
                break
        base = chosen.get("pricing") or {}
    if base is None:
        base = spec.get("pricing") or {}
    out = {k: float(base.get(k, 0) or 0) for k in ("cache_hit", "cache_miss", "output")}
    peak = spec.get("peak")
    if peak and not _is_peak(peak, t):
        out = {k: round(v / 2, 6) for k, v in out.items()}
    return out


def _parse_usage(raw):
    usage = raw if isinstance(raw, dict) else {}
    try:
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        hit = usage.get("prompt_cache_hit_tokens")
        if hit is None:
            det = usage.get("prompt_tokens_details")
            if isinstance(det, dict):
                hit = det.get("cached_tokens")
        hit = int(hit or 0)
        raw_miss = usage.get("prompt_cache_miss_tokens")
        miss = int(raw_miss) if raw_miss is not None else max(prompt - hit, 0)
        if hit < 0:
            hit = 0
        if prompt and hit > prompt:
            hit = prompt
        if miss < 0:
            miss = 0
        if prompt and miss > max(prompt - hit, 0):
            miss = max(prompt - hit, 0)
        total = int(usage.get("total_tokens") or (prompt + completion))
    except Exception:
        prompt = completion = hit = miss = total = 0
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "cache_hit_tokens": hit, "cache_miss_tokens": miss, "total_tokens": total}


def record_usage(purpose, provider, model, usage=None, ok=True, error=None, latency_ms=None, meta=None):
    """记一次模型调用：服务商、模型、tokens、缓存命中、实际单价、估算费用。"""
    t = _bj_now()
    u = _parse_usage(usage)
    pr = _pricing_for(provider, model, u["prompt_tokens"], t)
    cost = round((u["cache_hit_tokens"] * pr.get("cache_hit", 0)
                  + u["cache_miss_tokens"] * pr.get("cache_miss", 0)
                  + u["completion_tokens"] * pr.get("output", 0)) / 1_000_000, 6)
    rec = {
        "id": "use-" + uuid.uuid4().hex[:12],
        "ts": t.replace(microsecond=0).isoformat(),
        "purpose": purpose,
        "provider": provider,
        "provider_label": _provider_label(provider),
        "model": model,
        "model_label": _model_label(provider, model),
        "ok": bool(ok),
        "prompt_tokens": u["prompt_tokens"],
        "completion_tokens": u["completion_tokens"],
        "cache_hit_tokens": u["cache_hit_tokens"],
        "cache_miss_tokens": u["cache_miss_tokens"],
        "total_tokens": u["total_tokens"],
        "cache_hit_rate": round(u["cache_hit_tokens"] / u["prompt_tokens"], 4) if u["prompt_tokens"] else 0.0,
        "cost_cny": cost,
        "pricing": pr,
    }
    if latency_ms is not None:
        rec["latency_ms"] = int(latency_ms)
    if error:
        rec["error"] = str(error)[:300]
    if isinstance(meta, dict):
        for k in ("book", "chapter", "attempt", "fallback_from", "fallback_reason"):
            if meta.get(k) not in (None, ""):
                rec[k] = meta[k]
    with USAGE_LOCK:
        os.makedirs(USAGE_DIR, exist_ok=True)
        path = os.path.join(USAGE_DIR, t.strftime("%Y-%m-%d") + ".jsonl")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def _all_usage_records():
    out = []
    try:
        names = sorted(n for n in os.listdir(USAGE_DIR) if n.endswith(".jsonl"))
    except Exception:
        return out
    for name in names:
        try:
            with open(os.path.join(USAGE_DIR, name), encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(r, dict):
                        out.append(r)
        except Exception:
            continue
    return out


def _usage_totals(records):
    tot = {"requests": 0, "failed": 0, "prompt_tokens": 0, "completion_tokens": 0,
           "cache_hit_tokens": 0, "cache_miss_tokens": 0, "total_tokens": 0, "cost_cny": 0.0}
    for r in records:
        tot["requests"] += 1
        if not r.get("ok", True):
            tot["failed"] += 1
        for k in ("prompt_tokens", "completion_tokens", "cache_hit_tokens", "cache_miss_tokens", "total_tokens"):
            try:
                tot[k] += int(r.get(k) or 0)
            except Exception:
                pass
        try:
            tot["cost_cny"] += float(r.get("cost_cny") or 0)
        except Exception:
            pass
    tot["cost_cny"] = round(tot["cost_cny"], 6)
    tot["cache_hit_rate"] = round(tot["cache_hit_tokens"] / tot["prompt_tokens"], 4) if tot["prompt_tokens"] else 0.0
    return tot


def _usage_by_purpose(records):
    """按用途（自动分节 / 配音）汇总，给今日卡片显示一句明细。"""
    groups = {}
    for r in records:
        p = str(r.get("purpose") or "other")
        groups.setdefault(p, []).append(r)
    labels = {"auto_sections": "自动分节", "tts": "配音合成", "normalize": "格式整理"}
    out = {}
    for k, v in groups.items():
        tot = _usage_totals(v)
        tot["label"] = labels.get(k, k)
        out[k] = tot
    return out


def _usage_by_model_all(records):
    """从开始到现在按模型汇总（含每个模型的调用次数、token、费用）。"""
    groups = {}
    for r in records:
        key = "%s|%s" % (r.get("provider") or "", r.get("model") or r.get("model_label") or "未知")
        groups.setdefault(key, {"provider": r.get("provider") or "",
                                "provider_label": r.get("provider_label") or "",
                                "model": r.get("model") or "",
                                "model_label": r.get("model_label") or r.get("model") or "未知",
                                "purposes": set()}).setdefault("_recs", []).append(r)
        if r.get("purpose"):
            groups[key]["purposes"].add(str(r.get("purpose")))
    out = []
    for key, g in groups.items():
        row = {k: v for k, v in g.items() if k not in ("_recs", "purposes")}
        row.update(_usage_totals(g["_recs"]))
        row["key"] = key
        row["purposes"] = sorted(g["purposes"])
        out.append(row)
    out.sort(key=lambda x: (-float(x.get("cost_cny") or 0), -int(x.get("requests") or 0), x.get("model_label") or ""))
    return out


def usage_summary(days=30):
    t = _bj_now()
    today = t.strftime("%Y-%m-%d")
    week_from = (t.date() - timedelta(days=t.weekday())).isoformat()
    month = t.strftime("%Y-%m")
    recs = _all_usage_records()
    today_r = [r for r in recs if str(r.get("ts") or "")[:10] == today]
    week_r = [r for r in recs if week_from <= str(r.get("ts") or "")[:10] <= today]
    month_r = [r for r in recs if str(r.get("ts") or "")[:7] == month]
    by_model = {}
    for r in month_r:
        key = str(r.get("model_label") or r.get("model") or "未知")
        by_model.setdefault(key, []).append(r)
    recent = sorted(recs, key=lambda r: str(r.get("ts") or ""), reverse=True)[:20]
    all_tot = _usage_totals(recs)
    dates = sorted({str(r.get("ts") or "")[:10] for r in recs
                    if re.match(r"^\d{4}-\d{2}-\d{2}$", str(r.get("ts") or "")[:10])})
    first_date = dates[0] if dates else ""
    last_date = dates[-1] if dates else ""
    calendar_days = 0
    if first_date:
        try:
            first_d = datetime.strptime(first_date, "%Y-%m-%d").date()
            calendar_days = max(1, (t.date() - first_d).days + 1)
        except Exception:
            calendar_days = 0
    active_days = len(dates)
    total_cost = float(all_tot.get("cost_cny") or 0)
    daily_avg = round(total_cost / calendar_days, 6) if calendar_days else 0.0
    active_daily_avg = round(total_cost / active_days, 6) if active_days else 0.0
    today_obj = {"date": today, **_usage_totals(today_r), "by_purpose": _usage_by_purpose(today_r)}
    return {
        "today": today_obj,
        "week": {"from": week_from, "to": today, **_usage_totals(week_r)},
        "month": {"key": month, **_usage_totals(month_r)},
        "all": all_tot,
        "avg": {
            "first_date": first_date,
            "last_date": last_date,
            "calendar_days": calendar_days,
            "active_days": active_days,
            "daily_cny": daily_avg,
            "active_daily_cny": active_daily_avg,
        },
        "by_model": {k: _usage_totals(v) for k, v in by_model.items()},
        "by_model_all": _usage_by_model_all(recs),
        "recent": recent,
        "updated_at": _now_iso(),
        "days": days,
        "currency": "CNY",
        "unit": "元 / 百万 token",
    }


# ───────────────────────────── 通用模型调用 + 失败自动换模型 ─────────────────────────────
def _extract_json_object(raw):
    """从模型回复里抠出 JSON 对象（容忍 ```json 围栏和前后废话）。"""
    text = (raw or "").strip()
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```\s*$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    a = text.find("{")
    b = text.rfind("}")
    if a >= 0 and b > a:
        return json.loads(text[a:b + 1])
    raise ValueError("返回内容不是 JSON")


def _normalize_sections(obj, n):
    """把模型返回的 [{title,start}] 规整成 qa.json 的 items（si/siEnd 从 0 开始，连续覆盖全文）。"""
    raw = obj.get("sections") if isinstance(obj, dict) else None
    if not isinstance(raw, list) or not raw:
        raise ValueError("返回的 JSON 里没有 sections")
    secs = []
    for x in raw:
        if not isinstance(x, dict):
            continue
        st = x.get("start", x.get("start_sentence", x.get("si")))
        try:
            st = int(st)
        except (TypeError, ValueError):
            continue
        if st < 1 or st > n:
            continue
        title = re.sub(r"\s+", " ", str(x.get("title") or x.get("name") or "")).strip()[:40]
        if not title:
            title = "第 %d 节" % (len(secs) + 1)
        secs.append((st, title))
    if not secs:
        raise ValueError("没有给出有效的分节起始句")
    secs.sort(key=lambda t: t[0])
    ded = []
    for st, title in secs:
        if ded and ded[-1][0] == st:
            continue
        ded.append((st, title))
    if ded[0][0] != 1:
        ded[0] = (1, ded[0][1])       # 前面漏掉的句子归到第一节，保证从头覆盖
    items = []
    for i, (st, title) in enumerate(ded):
        end = (ded[i + 1][0] - 1) if i + 1 < len(ded) else n
        if end < st:
            continue
        items.append({
            "id": "s%02d" % (len(items) + 1),
            "si": st - 1,
            "siEnd": end - 1,
            "title": title,
            "kind": "toc",
        })
    if not items:
        raise ValueError("分节范围不合法")
    return items


def _sections_messages(segments, title):
    n = len(segments)
    lines = []
    for i, seg in enumerate(segments):
        txt = re.sub(r"\s+", " ", str((seg or {}).get("text") or "")).strip()
        if txt:
            lines.append("%d. %s" % (i + 1, txt))
    if not lines:
        raise ValueError("这一章没有可用的句子数据")
    user_content = (
        "文章标题：%s\n总句数：%d\n\n带编号全文：\n%s"
        % (title or "未命名", n, "\n".join(lines))
    )
    return [
        {"role": "system", "content": AUTO_SECTIONS_SYSTEM},
        {"role": "user", "content": user_content},
    ], n


class LLMAttemptError(Exception):
    def __init__(self, message, usage=None, code="", friendly=""):
        super().__init__(message)
        self.message = message
        self.usage = usage
        self.code = code
        self.friendly = friendly or message


def _friendly_http_error(provider, model, code, detail):
    low = (detail or "").lower()
    plabel = _provider_label(provider)
    if "not activated" in low or "not activate" in low or "未开通" in detail or "未激活" in detail:
        return "还没开通这个模型（到%s控制台开通后再试）" % plabel
    if code in (401, 403):
        return "%s Key 不对或没权限（HTTP %d）" % (plabel, code)
    if code == 404:
        return "模型名或接口地址不对（%s / %s）" % (plabel, model)
    if code == 429:
        return "被限流或余额不足（HTTP 429）"
    return "%s 调用失败（HTTP %d）：%s" % (plabel, code, (detail or "未知错误")[:180])


def _call_one_model(provider, model, messages, n, cfg, meta, timeout=120,
                    purpose="auto_sections", max_tokens=None, parser=None):
    """调用指定服务商/模型一次；成功返回 (result, usage_rec)，失败抛 LLMAttemptError（带用量记录）。
    默认 purpose=auto_sections、默认解析自动分节 JSON；粘贴格式整理时传入 purpose="normalize" 和 parser。"""
    key = (((cfg.get("providers") or {}).get(provider) or {}).get("api_key") or "").strip()
    if not key:
        raise LLMAttemptError("还没配置 %s Key" % _provider_label(provider), code="no_key", friendly="还没配置 %s Key，请到设置里填一下。" % _provider_label(provider))
    spec = _model_spec(provider, model)
    if not spec:
        raise LLMAttemptError("未知模型：%s / %s" % (provider, model), code="bad_model")
    pcfg = cfg["providers"][provider]
    base = _normalize_base_url(pcfg.get("base_url"), provider)
    url = base + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": 0.2,
        "max_tokens": int(max_tokens or spec.get("max_tokens") or 2500),
        "response_format": {"type": "json_object"},
    }
    if provider in ("deepseek", "mimo"):
        on = bool(spec.get("mimo_thinking" if provider == "mimo" else "deepseek_thinking", False))
        payload["thinking"] = {"type": "enabled" if on else "disabled"}
        if provider == "mimo" and not on:
            payload["temperature"] = 0.3
    elif provider == "bailian" and "qwen_thinking" in spec:
        payload["enable_thinking"] = bool(spec.get("qwen_thinking"))

    class _HTTPFail(Exception):
        def __init__(self, code, detail):
            self.code = code
            self.detail = detail
            super().__init__("HTTP %d" % code)

    def do_post(p):
        req = UrlRequest(url, data=json.dumps(p, ensure_ascii=False).encode("utf-8"),
                         headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
                         method="POST")
        try:
            with urlopen_req(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except UrlHTTPError as e:
            try:
                raw = e.read().decode("utf-8", "replace")
            except Exception:
                raw = ""
            detail = raw
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    err = obj.get("error")
                    if isinstance(err, dict):
                        detail = str(err.get("message") or raw)
                    elif isinstance(err, str):
                        detail = err
                    else:
                        detail = str(obj.get("message") or raw)
            except Exception:
                pass
            raise _HTTPFail(e.code, re.sub(r"\s+", " ", str(detail or "")).strip()[:300])

    started = time.time()
    try:
        try:
            data = do_post(payload)
        except _HTTPFail as f:
            # 个别模型/网关不认识 response_format 时，去掉它再试一次；未开通模型不白白重试
            low = f.detail.lower()
            if f.code == 400 and "not activated" not in low and "response_format" in low:
                p2 = dict(payload)
                p2.pop("response_format", None)
                data = do_post(p2)
            else:
                raise
    except _HTTPFail as f:
        latency_ms = int((time.time() - started) * 1000)
        friendly = _friendly_http_error(provider, model, f.code, f.detail)
        rec = record_usage(purpose, provider, model, {}, ok=False,
                           error=friendly, latency_ms=latency_ms, meta=meta)
        raise LLMAttemptError(friendly, usage=rec, code="http_%d" % f.code, friendly=friendly)
    except Exception as e:
        latency_ms = int((time.time() - started) * 1000)
        friendly = "调用 %s 失败：%s" % (_provider_label(provider), str(e)[:160] or e.__class__.__name__)
        rec = record_usage(purpose, provider, model, {}, ok=False,
                           error=friendly, latency_ms=latency_ms, meta=meta)
        raise LLMAttemptError(friendly, usage=rec, code="network", friendly=friendly)

    latency_ms = int((time.time() - started) * 1000)
    usage_raw = data.get("usage") if isinstance(data, dict) else {}
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        friendly = "%s 返回格式异常（没有 choices）" % _provider_label(provider)
        rec = record_usage(purpose, provider, model, usage_raw, ok=False,
                           error=friendly, latency_ms=latency_ms, meta=meta)
        raise LLMAttemptError(friendly, usage=rec, code="bad_response", friendly=friendly)
    try:
        if parser:
            result = parser(content)
        else:
            obj = _extract_json_object(content)
            result = _normalize_sections(obj, n)
    except Exception as e:
        label = "整理格式失败" if purpose == "normalize" else "返回格式异常"
        friendly = "%s %s：%s" % (_model_label(provider, model), label, str(e)[:140])
        rec = record_usage(purpose, provider, model, usage_raw, ok=False,
                           error=friendly, latency_ms=latency_ms, meta=meta)
        raise LLMAttemptError(friendly, usage=rec, code="bad_content", friendly=friendly)
    rec = record_usage(purpose, provider, model, usage_raw, ok=True,
                       latency_ms=latency_ms, meta=meta)
    return result, rec


def _candidate_models(cfg):
    act = cfg.get("active") or dict(LLM_DEFAULTS["active"])
    primary = (act.get("provider"), act.get("model"))
    out = [primary]
    if cfg.get("auto_fallback", True):
        for pair in LLM_PRIORITY:
            if pair != primary:
                out.append(pair)
    seen = set()
    res = []
    for pair in out:
        if pair in seen or not _model_spec(*pair):
            continue
        seen.add(pair)
        res.append(pair)
    return res


def sections_with_fallback(segments, title, cfg, meta=None):
    """先试主模型；失败且开了自动切换时，按优先级换下一个有 Key 的模型。
    返回 (items, final_usage_rec, final_provider, final_model, attempts)。全失败抛 LLMAttemptError(带 attempts)。"""
    messages, n = _sections_messages(segments, title)
    candidates = _candidate_models(cfg)
    attempts = []
    last_err = None
    tried_keyed = False
    for idx, (prov, model) in enumerate(candidates):
        pcfg = (cfg.get("providers") or {}).get(prov) or {}
        if not (pcfg.get("api_key") or "").strip():
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": False, "skipped": "no_key",
                "error": "还没配置 %s Key" % _provider_label(prov),
            })
            continue
        tried_keyed = True
        m = dict(meta or {})
        m["attempt"] = idx + 1
        if attempts:
            m["fallback_from"] = attempts[-1].get("model") or ""
        try:
            items, rec = _call_one_model(prov, model, messages, n, cfg, m)
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": True,
                "usage": rec,
            })
            return items, rec, prov, model, attempts
        except LLMAttemptError as e:
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": False,
                "error": e.friendly, "code": e.code, "usage": e.usage,
            })
            last_err = e
            if e.code == "no_key":
                tried_keyed = False
    if not tried_keyed:
        raise LLMAttemptError("还没配置任何模型的 Key（建议先填阿里云百炼 Key），请点右上角 ⚙ 设置里填一下。",
                              code="no_key", friendly="还没配置任何模型的 Key（建议先填阿里云百炼 Key），请点右上角 ⚙ 设置里填一下。")
    msg = last_err.friendly if last_err else "自动分节失败"
    if len(attempts) > 1:
        msg = "所有模型都失败了：" + "；".join(
            "%s：%s" % (a.get("model_label") or a.get("model"), a.get("error") or "") for a in attempts if a.get("error"))
    err = LLMAttemptError(msg, code="llm_failed", friendly=msg)
    err.attempts = attempts
    raise err


def normalize_paste_with_fallback(text, mode, title_hint, cfg, meta=None):
    """粘贴生成的 AI 自动整理：把任意格式整理成标准朗读文本或标准问答卡片。
    先试主模型；失败且开了自动切换时按优先级换下一个有 Key 的模型。
    返回 norm 字典（带 model / usage / attempts）；全失败抛 LLMAttemptError（带 attempts）。"""
    mode = "cards" if mode == "cards" else "text"
    messages = _normalize_messages(text, mode, title_hint)
    max_tokens = min(PASTE_NORM_MAX_TOKENS, max(3000, int(len(text) * 1.5) + 800))
    candidates = _candidate_models(cfg)
    attempts = []
    last_err = None
    tried_keyed = False

    def parse(content):
        return _normalize_paste_obj(_extract_json_object(content), mode, title_hint)

    for idx, (prov, model) in enumerate(candidates):
        pcfg = (cfg.get("providers") or {}).get(prov) or {}
        if not (pcfg.get("api_key") or "").strip():
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": False, "skipped": "no_key",
                "error": "还没配置 %s Key" % _provider_label(prov),
            })
            continue
        tried_keyed = True
        m = dict(meta or {})
        m["attempt"] = idx + 1
        if attempts:
            m["fallback_from"] = attempts[-1].get("model") or ""
        try:
            norm, rec = _call_one_model(prov, model, messages, 0, cfg, m,
                                        purpose="normalize", timeout=PASTE_NORM_TIMEOUT,
                                        max_tokens=max_tokens, parser=parse)
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": True, "usage": rec,
            })
            norm["provider"] = prov
            norm["provider_label"] = _provider_label(prov)
            norm["model"] = model
            norm["model_label"] = _model_label(prov, model)
            norm["fallback_used"] = len([a for a in attempts if a.get("ok")]) > 0 and any(
                not a.get("ok") and not a.get("skipped") for a in attempts)
            norm["attempts"] = attempts
            norm["usage"] = {
                "input_tokens": rec.get("prompt_tokens", 0),
                "output_tokens": rec.get("completion_tokens", 0),
                "total_tokens": rec.get("total_tokens", 0),
                "cache_hit_tokens": rec.get("cache_hit_tokens", 0),
                "cache_hit_rate": rec.get("cache_hit_rate", 0),
                "cost_cny": rec.get("cost_cny", 0),
                "latency_ms": rec.get("latency_ms", 0),
            }
            return norm
        except LLMAttemptError as e:
            attempts.append({
                "provider": prov, "provider_label": _provider_label(prov), "model": model,
                "model_label": _model_label(prov, model), "ok": False,
                "error": e.friendly, "code": e.code, "usage": getattr(e, "usage", None),
            })
            last_err = e
            if e.code == "no_key":
                tried_keyed = False
    if not tried_keyed:
        msg = "还没配置任何模型的 Key。请到右上角 ⚙ 设置里填阿里云百炼 Key，或取消勾选「AI 自动整理格式」按原格式生成。"
        raise LLMAttemptError(msg, code="no_key", friendly=msg)
    msg = last_err.friendly if last_err else "格式整理失败"
    if len([a for a in attempts if a.get("error")]) >= 1:
        msg = "格式整理没有成功：" + "；".join(
            "%s：%s" % (a.get("model_label") or a.get("model"), a.get("error") or "")
            for a in attempts if a.get("error"))
    err = LLMAttemptError(msg, code="llm_failed", friendly=msg)
    err.attempts = attempts
    raise err


def _split_normalize_chunks(text, limit=PASTE_NORM_CHUNK_CHARS):
    """把超长原文切成不超过 limit 字的块，优先按 Markdown 标题/分隔线、空行、句子切。"""
    text = text or ""
    if len(text) <= limit:
        return [text]
    starts = [0]
    for m in re.finditer(r"(?m)^(?=#{1,6}\s|---\s*$)", text):
        if m.start() > 0:
            starts.append(m.start())
    segs = []
    for i, a in enumerate(starts):
        b = starts[i + 1] if i + 1 < len(starts) else len(text)
        if b > a:
            segs.append(text[a:b])

    def split_oversized(seg):
        if len(seg) <= limit:
            return [seg]
        paras = [x.strip() for x in re.split(r"\n\s*\n", seg) if x.strip()]
        out = []
        for para in paras:
            if len(para) <= limit:
                out.append(para)
                continue
            sents = re.findall(r"[^。！？!?；;\n]*[。！？!?；;\n]|[^。！？!?；;\n]+", para)
            cur = ""
            for sen in sents:
                if len(sen) > limit:
                    if cur.strip():
                        out.append(cur.strip()); cur = ""
                    for k in range(0, len(sen), limit):
                        out.append(sen[k:k + limit])
                elif cur and len(cur) + len(sen) > limit:
                    out.append(cur.strip()); cur = sen
                else:
                    cur += sen
            if cur.strip():
                out.append(cur.strip())
        return out

    units = []
    for seg in segs:
        units.extend(split_oversized(seg))
    chunks = []
    cur = ""
    for unit in units:
        unit = (unit or "").strip()
        if not unit:
            continue
        if cur and len(cur) + 2 + len(unit) > limit:
            chunks.append(cur)
            cur = unit
        else:
            cur = (cur + "\n\n" + unit) if cur else unit
    if cur:
        chunks.append(cur)
    return chunks or [text]


def normalize_paste_chunked(text, mode, title_hint, cfg, meta=None):
    """AI 自动整理（长文版）：把原文分块交给 normalize_paste_with_fallback，再把结果合并。"""
    chunks = _split_normalize_chunks(text, PASTE_NORM_CHUNK_CHARS)
    if len(chunks) <= 1:
        return normalize_paste_with_fallback(text, mode, title_hint, cfg, meta)

    total_attempts = []
    agg = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
           "cache_hit_tokens": 0, "cache_miss_tokens": 0, "cost_cny": 0.0,
           "latency_ms": 0}
    cards = []
    seen_q = {}
    texts = []
    first = None
    for idx, ch in enumerate(chunks):
        m = dict(meta or {})
        m["part"] = idx + 1
        m["parts"] = len(chunks)
        try:
            n = normalize_paste_with_fallback(ch, mode, title_hint if idx == 0 else "", cfg, m)
        except LLMAttemptError as e:
            e.attempts = total_attempts + list(getattr(e, "attempts", []) or [])
            raise
        total_attempts.extend(n.get("attempts") or [])
        if first is None:
            first = n
        u = n.get("usage") or {}
        for k in ("input_tokens", "output_tokens", "total_tokens", "cache_hit_tokens",
                  "cache_miss_tokens", "latency_ms"):
            try:
                agg[k] += int(u.get(k) or 0)
            except Exception:
                pass
        try:
            agg["cost_cny"] += float(u.get("cost_cny") or 0)
        except Exception:
            pass
        if mode == "cards":
            for c in n.get("cards") or []:
                q = c.get("q") or ""
                if q and q not in seen_q:
                    seen_q[q] = 1
                    cards.append({"q": q, "a": c.get("a") or ""})
        else:
            t = (n.get("text") or "").strip()
            if idx > 0:
                t = re.sub(r"^\s*标题\s*[：:][^\n]*\n+", "", t, count=1).strip()
            if t:
                texts.append(t)
    if mode == "cards":
        merged_text = "\n\n".join("问题：%s\n答案：%s" % (c["q"], c["a"]) for c in cards)
        merged = {"title": (first or {}).get("title") or "", "text": merged_text, "cards": cards}
    else:
        merged = {"title": (first or {}).get("title") or "", "text": "\n\n".join(texts).strip()}
    if not title_hint and len(chunks) > 1 and merged.get("title"):
        t = re.sub(r"[\s·:：-]*\d+\s*[-–—~～至]\s*\d+\s*$", "", merged["title"]).strip()
        t = re.sub(r"[\s·（(]*(?:上|下)半?(?:部|分)?[）)]*\s*$", "", t).strip()
        if t:
            merged["title"] = t
    hit = agg["cache_hit_tokens"]
    den = hit + agg["cache_miss_tokens"]
    agg["cache_hit_rate"] = round(hit / den, 4) if den else 0.0
    agg["cost_cny"] = round(agg["cost_cny"], 6)
    merged.update({
        "provider": (first or {}).get("provider"),
        "provider_label": (first or {}).get("provider_label"),
        "model": (first or {}).get("model"),
        "model_label": (first or {}).get("model_label"),
        "fallback_used": any(bool(n.get("fallback_used")) for n in [first] if n) or any(
            (not a.get("ok")) and (not a.get("skipped")) for a in total_attempts),
        "attempts": total_attempts,
        "usage": agg,
    })
    return merged


def _normalize_cost_from_attempts(attempts):
    total = 0.0
    for a in attempts or []:
        u = a.get("usage") if isinstance(a, dict) else None
        if isinstance(u, dict):
            try:
                total += float(u.get("cost_cny") or 0)
            except Exception:
                pass
    return round(total, 6)


class Handler(SimpleHTTPRequestHandler):
    """静态文件 + Range 支持 + 禁缓存。"""

    protocol_version = "HTTP/1.1"
    timeout = 5                 # 空闲超过 5 秒就断开，别留一堆挂着的线程
    _sent = None

    # ---------- 记录已发出的头，避免重复 ----------
    def send_header(self, key, value):
        if self._sent is None:
            self._sent = set()
        self._sent.add(key.lower())
        super().send_header(key, value)

    def end_headers(self):
        sent = self._sent or set()
        if "cache-control" not in sent:
            self.send_header("Cache-Control", "no-store, must-revalidate")
        if "accept-ranges" not in sent:
            self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    # ---------- GET 入口：有 Range 就走 206 ----------
    def do_GET(self):
        self._sent = None
        parsed = urlparse(self.path)
        ep = parsed.path.rstrip("/")
        if ep == "/api/llm-config":
            return self._reply_json(200, llm_public(load_llm_config()))
        if ep == "/api/usage":
            try:
                qs = parse_qs(parsed.query)
                days = int((qs.get("days") or ["30"])[0])
            except Exception:
                days = 30
            days = max(1, min(days, 365))
            return self._reply_json(200, {"ok": True, **usage_summary(days)})
        if ep in ("/api/qa", "/api/srs"):
            book = self._safe_book((parse_qs(parsed.query).get("book") or [""])[0])
            if not book:
                return self._reply_json(400, {"ok": False, "error": "bad book"})
            if ep == "/api/qa":
                qa_path, _ = self._book_path("qa", book)
                return self._reply_json(200, self._read_qa(qa_path))
            srs_path, _ = self._book_path("srs", book)
            return self._reply_json(200, self._read_doc(srs_path, "cards"))
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        if rng and os.path.isfile(path):
            m = RANGE_RE.match(rng.strip())
            if m:
                return self._send_range(path, m)
        return super().do_GET()

    def _send_range(self, path, m):
        size = os.path.getsize(path)
        a, b = m.group(1), m.group(2)

        if a == "":                                 # bytes=-500 取末尾
            if b == "":
                return super().do_GET()
            start, end = max(0, size - int(b)), size - 1
        else:
            start = int(a)
            end = int(b) if b else size - 1
            if end >= size:
                end = size - 1

        if start > end or start >= size:            # 超范围
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path) or "application/octet-stream")
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()

        left = end - start + 1
        try:
            with open(path, "rb") as f:
                f.seek(start)
                while left > 0:
                    data = f.read(min(CHUNK, left))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
        except (BrokenPipeError, ConnectionResetError):
            pass                                    # 浏览器拖动 seek 会主动掐断，正常

    # ---------- 浏览器直接关连接时不要吐 traceback ----------
    # HTTP/1.1 会保持长连接，过一会儿浏览器自己关掉；python 自带的实现
    # 会把 ConnectionResetError 一路抛到线程里，终端上刷一片红字。
    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection = True

    # ---------- 注释 / 进度按「书 / 课」分桶：data/<source>/<book>/notes.json ----------
    MAX_BODY = 16 * 1024 * 1024
    BOOK_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)?$")

    def _safe_book(self, raw):
        """bookId 形如 hp/book1；只放行小写字母数字和连字符，挡住 ../ 穿越。"""
        raw = (raw or "").strip()
        if not raw or ".." in raw or not self.BOOK_RE.match(raw):
            return None
        return raw

    def _book_path(self, kind, book):
        """kind: notes / srs / qa → (当前文件, 上一版备份文件)，都落在 data/<book>/ 下。"""
        d = os.path.join(ROOT, "data", *book.split("/"))
        return os.path.join(d, kind + ".json"), os.path.join(d, kind + ".prev.json")

    def _reply_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_doc(self, path, key):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            if isinstance(doc, dict) and isinstance(doc.get(key), dict):
                return doc
        except Exception:
            pass
        return {"v": 1, key: {}, "updatedAt": None} if key == "cards" else {"v": 1, "updatedAt": None, "entries": {}}

    def _read_qa(self, path):
        """问答清单（每章一份）：{v, updatedAt, chapters: {"2": {title, items:[{id,si,siEnd,title,q,a}]}}}。"""
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            if isinstance(doc, dict) and isinstance(doc.get("chapters"), dict):
                return doc
        except Exception:
            pass
        return {"v": 1, "updatedAt": None, "chapters": {}}

    def _write_json(self, path, prev, doc):
        d = os.path.dirname(path)
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            if os.path.isfile(path):
                shutil.copyfile(path, prev)      # 留上一版
            os.replace(tmp, path)                # 原子替换
        except Exception as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise e

    def _handle_bailian_decision(self, body):
        """本地转发到阿里云百炼 decision-model；Key 与业务空间 ID 可来自请求头或环境变量。"""
        key = (self.headers.get("X-Bailian-Key") or os.environ.get("DASHSCOPE_API_KEY") or os.environ.get("BAILIAN_API_KEY") or "").strip()
        workspace = (self.headers.get("X-Bailian-Workspace") or os.environ.get("BAILIAN_WORKSPACE_ID") or os.environ.get("DASHSCOPE_WORKSPACE_ID") or "").strip()
        if not key:
            return self._reply_json(401, {"error": {"message": "缺少百炼 API Key"}})
        if not workspace or not re.match(r"^[A-Za-z0-9_-]+$", workspace):
            return self._reply_json(400, {"error": {"message": "缺少或写错了百炼业务空间 ID（WorkspaceId）"}})
        state = body.get("state") if isinstance(body, dict) else None
        questions = body.get("questions") if isinstance(body, dict) else None
        if state is None or not isinstance(questions, dict) or not questions:
            return self._reply_json(400, {"error": {"message": "缺少 state 或 questions"}})
        payload = {
            "model": str(body.get("model") or "decision-model"),
            "state": state,
            "questions": questions,
        }
        url = "https://%s.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone" % workspace
        req = UrlRequest(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer %s" % key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen_req(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return self._reply_json(200, json.loads(raw))
        except UrlHTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw)
            except Exception:
                err = {"error": {"message": raw[:300] or ("HTTP %d" % e.code)}}
            return self._reply_json(e.code, err)
        except Exception as e:
            if "Hostname mismatch" in str(e) or "CERTIFICATE_VERIFY_FAILED" in str(e):
                return self._reply_json(400, {"error": {"message": "业务空间 ID 可能写错了（WorkspaceId），请从百炼控制台重新复制"}})
            return self._reply_json(502, {"error": {"message": "百炼请求失败：%s" % e}})

    # ---------- 粘贴生成：POST /api/paste、POST /api/paste-delete ----------
    def _paste_python(self):
        """找带 edge-tts 的解释器：环境变量 ECHO_PASTE_PY → 默认 py312 → 当前解释器。"""
        cands = [os.environ.get("ECHO_PASTE_PY"), PASTE_PY_DEFAULT, shutil.which("python3.12")]
        for c in cands:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return sys.executable

    def _read_json_body(self):
        """读 JSON body；失败时已经把错误回给浏览器，返回 None。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._reply_json(411, {"ok": False, "error": "need Content-Length"})
            return None
        if length <= 0:
            self._reply_json(411, {"ok": False, "error": "empty body"})
            return None
        if length > self.MAX_BODY:
            self._reply_json(413, {"ok": False, "error": "body too large"})
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            self._reply_json(400, {"ok": False, "error": "bad json: %s" % e})
            return None

    def _fmt_secs(self, sec):
        try:
            sec = int(round(float(sec or 0)))
        except Exception:
            sec = 0
        return "%d:%02d" % (sec // 60, sec % 60)

    def _handle_paste(self, body):
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._reply_json(400, {"ok": False, "error": "先粘贴一段文字。"})
        if len(text) > PASTE_MAX_CHARS:
            return self._reply_json(400, {"ok": False, "error": "文字太长了（上限约 20 万字、约 12 万 token），请分两段粘贴。"})
        voice = str(body.get("voice") or "auto").strip()
        if voice not in PASTE_VOICES:
            voice = "auto"
        engine = str(body.get("engine") or "auto").strip().lower()
        if engine not in PASTE_ENGINES:
            engine = "auto"
        mode = str(body.get("mode") or "text").strip().lower()
        if mode not in ("text", "cards"):
            mode = "text"
        try:
            rate = float(body.get("rate") or 1.0)
        except (TypeError, ValueError):
            rate = 1.0
        rate = max(0.5, min(1.5, round(rate, 2)))
        title = str(body.get("title") or "").strip()[:80]
        collection = str(body.get("collection") or "drafts").strip().lower()
        if collection not in PASTE_COLLECTIONS:
            collection = "drafts"
        normalize = body.get("normalize", False)
        if isinstance(normalize, str):
            normalize = normalize.strip().lower() not in ("", "0", "false", "no", "off")
        else:
            normalize = bool(normalize)

        # 草稿编号：时间戳；同一秒撞了就加 -2、-3……
        base = time.strftime("%Y%m%d-%H%M%S")
        slug = base
        n = 2
        while (os.path.exists(os.path.join(ROOT, "data", collection, slug)) or
               os.path.exists(os.path.join(ROOT, "audio", collection, slug + ".mp3"))):
            slug = "%s-%d" % (base, n)
            n += 1

        norm = None
        norm_payload = None
        if normalize:
            cfg = load_llm_config()
            try:
                norm = normalize_paste_chunked(
                    text, mode, title, cfg,
                    {"book": collection + "/" + slug, "chapter": 1},
                )
            except LLMAttemptError as e:
                spent = _normalize_cost_from_attempts(getattr(e, "attempts", []))
                msg = e.friendly
                if spent > 0:
                    msg += "（这次格式整理已产生费用：¥%.6f，已记入今日费用）" % spent
                out = {"ok": False, "error": msg, "code": e.code}
                if spent > 0:
                    out["normalize_failed_cost"] = spent
                return self._reply_json(500, out)

            text = norm["text"]
            if not title and norm.get("title"):
                title = str(norm["title"])[:80]
            u = norm.get("usage") or {}
            norm_payload = {
                "model": norm.get("model"),
                "model_label": norm.get("model_label"),
                "provider": norm.get("provider"),
                "provider_label": norm.get("provider_label"),
                "fallback_used": bool(norm.get("fallback_used")),
                "usage": u,
            }

        def paste_fail(code, err):
            payload = {"ok": False, "error": err}
            if norm_payload:
                payload["normalize"] = norm_payload
                cost = float((norm_payload.get("usage") or {}).get("cost_cny") or 0)
                if cost > 0:
                    payload["error"] = "%s（格式整理已产生费用：¥%.6f，已记入今日费用）" % (err, cost)
            return self._reply_json(code, payload)

        script = os.path.join(ROOT, "tools", "paste_tts.py")
        if not os.path.isfile(script):
            return paste_fail(500, "找不到 tools/paste_tts.py")
        cmd = [self._paste_python(), script, "--root", ROOT, "--slug", slug,
               "--title", title, "--voice", voice, "--rate", str(rate),
               "--engine", engine, "--mode", mode, "--collection", collection]
        try:
            proc = subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=PASTE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return paste_fail(504, "合成超时了（超过 60 分钟），请把文字拆短一点再试。")
        except Exception as e:
            return paste_fail(500, "启动合成进程失败：%s" % e)

        raw_out = (proc.stdout or b"").decode("utf-8", "replace").strip()
        res = None
        for line in reversed(raw_out.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    res = json.loads(line)
                    break
                except Exception:
                    continue
        if not isinstance(res, dict) or not res.get("ok"):
            err = (res or {}).get("error") if isinstance(res, dict) else None
            if not err:
                tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()
                err = (tail[-1] if tail else "合成程序没有返回结果（退出码 %s）" % proc.returncode)
            return paste_fail(500, err)

        book_id = res.get("book")
        if not self._safe_book(book_id) or not book_id.startswith(collection + "/"):
            return paste_fail(500, "合成结果编号不合法")
        engine_label = res.get("model_label") or (QWEN_TTS_LABEL if res.get("engine") == "qwen" else "Edge TTS")
        try:
            self._register_paste(collection, book_id, res.get("title") or "粘贴朗读",
                                 res.get("count") or 0, res.get("duration") or 0,
                                 engine_label=engine_label,
                                 mode=res.get("mode") or mode,
                                 qa_count=int(res.get("qa_count") or 0))
        except Exception as e:
            return paste_fail(500, "登记到 sources.json 失败：%s" % e)
        if norm_payload:
            res["normalize"] = norm_payload
            try:
                npath = os.path.join(ROOT, "data", collection, slug, "normalized.txt")
                with open(npath, "w", encoding="utf-8") as fh:
                    fh.write(norm.get("text", "") + "\n")
            except Exception as e:
                res["normalize"]["save_error"] = str(e)
        if res.get("engine") == "qwen":
            u = res.get("tts_usage") if isinstance(res.get("tts_usage"), dict) else {}
            try:
                rec = record_usage(
                    "tts", "bailian", QWEN_TTS_MODEL,
                    usage={
                        "prompt_tokens": u.get("input_tokens", 0),
                        "completion_tokens": u.get("output_tokens", 0),
                        "total_tokens": u.get("total_tokens", 0),
                    },
                    ok=True,
                    latency_ms=res.get("elapsed_ms"),
                    meta={
                        "book": book_id,
                        "chapter": 1,
                        "fallback_from": "edge" if res.get("fallback_from") == "edge" else "",
                        "fallback_reason": (res.get("fallback_error") or "")[:300],
                    },
                )
                res["tts_usage"] = {
                    "input_tokens": rec.get("prompt_tokens", 0),
                    "output_tokens": rec.get("completion_tokens", 0),
                    "total_tokens": rec.get("total_tokens", 0),
                    "characters": int(u.get("characters") or 0),
                    "cost_cny": rec.get("cost_cny", 0),
                    "pricing": rec.get("pricing") or {},
                    "latency_ms": rec.get("latency_ms"),
                    "usage_id": rec.get("id"),
                }
            except Exception as e:
                res["usage_error"] = str(e)
        try:
            gen_info = self._generation_from_paste_result(res, norm_payload)
            self._save_generation_info(collection, slug, gen_info)
            res["generation"] = gen_info
        except Exception as e:
            res["generation_save_error"] = str(e)
        res["ok"] = True
        res["source"] = collection
        res["collection"] = collection
        return self._reply_json(200, res)

    def _generation_from_paste_result(self, res, norm_payload):
        """把这次粘贴生成的「谁做的 MP3/文稿 + 本地估算花了多少钱」整理成一份可落盘的信息。"""
        engine = str(res.get("engine") or "").strip().lower()
        if engine not in ("qwen", "edge"):
            engine = "edge" if str(res.get("model") or "") == "edge-tts" else "qwen"
        if engine == "edge":
            tts = {
                "engine": "edge",
                "model": res.get("model") or "edge-tts",
                "label": res.get("model_label") or "Edge TTS",
                "free": True,
                "cost_cny": 0.0,
                "cost_source": "free",
            }
        else:
            u = res.get("tts_usage") if isinstance(res.get("tts_usage"), dict) else {}
            c = u.get("cost_cny")
            try:
                c = round(float(c), 6) if c is not None else None
            except (TypeError, ValueError):
                c = None
            tts = {
                "engine": "qwen",
                "model": res.get("model") or QWEN_TTS_MODEL,
                "label": res.get("model_label") or QWEN_TTS_LABEL,
                "free": False,
                "cost_cny": c,
                "cost_source": "estimated" if c is not None else "unknown",
            }
            if u:
                tts["usage"] = {
                    "input_tokens": int(u.get("input_tokens") or 0),
                    "output_tokens": int(u.get("output_tokens") or 0),
                    "total_tokens": int(u.get("total_tokens") or 0),
                    "requests": 1,
                }
        gen = {
            "v": 1,
            "tts": tts,
            "cost_kind": "estimated",
            "source": res.get("source") or "",
        }
        if res.get("fallback_from") == "edge" and engine == "qwen":
            gen["fallback_from"] = "edge"
            reason = str(res.get("fallback_error") or "").strip()
            if reason:
                gen["fallback_reason"] = reason[:300]
        if norm_payload:
            nu = norm_payload.get("usage") if isinstance(norm_payload.get("usage"), dict) else {}
            try:
                nc = round(float(nu.get("cost_cny") or 0), 6)
            except (TypeError, ValueError):
                nc = 0.0
            gen["normalize"] = {
                "model": norm_payload.get("model") or "",
                "label": norm_payload.get("model_label") or norm_payload.get("model") or "格式整理模型",
                "cost_cny": nc,
                "cost_source": "estimated",
                "usage": {
                    "input_tokens": int(nu.get("input_tokens") or 0),
                    "output_tokens": int(nu.get("output_tokens") or 0),
                    "total_tokens": int(nu.get("total_tokens") or 0),
                    "requests": 1,
                },
            }
        if tts.get("cost_cny") is None:
            gen["total_cost_cny"] = None
        else:
            total = float(tts.get("cost_cny") or 0)
            if gen.get("normalize"):
                total += float(gen["normalize"].get("cost_cny") or 0)
            gen["total_cost_cny"] = round(total, 6)
        gen["billing_note"] = "本地按标价估算，不是阿里云实际扣款；免费额度内实际账单可能为 ¥0，以阿里云账单为准。"
        return gen

    def _write_json_atomic(self, path, doc):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, path)

    def _save_generation_info(self, collection, slug, generation):
        """把生成信息同时写进 ch01.sentences.json 的 meta 和 index.json 的章节条目。"""
        ddir = os.path.join(ROOT, "data", collection, slug)
        spath = os.path.join(ddir, "ch01.sentences.json")
        ipath = os.path.join(ddir, "index.json")
        with open(spath, encoding="utf-8") as fh:
            doc = json.load(fh)
        meta = doc.get("meta")
        if not isinstance(meta, dict):
            meta = {}
            doc["meta"] = meta
        if not generation.get("source") and meta.get("source"):
            generation["source"] = meta.get("source")
        meta["tts_engine"] = generation["tts"].get("engine") or meta.get("tts_engine")
        meta["tts_model"] = generation["tts"].get("model") or meta.get("tts_model")
        meta["generation"] = generation
        self._write_json_atomic(spath, doc)
        try:
            with open(ipath, encoding="utf-8") as fh:
                idx = json.load(fh)
            chapters = idx.get("chapters") if isinstance(idx, dict) else None
            if isinstance(chapters, list) and chapters:
                chapters[0]["generation"] = generation
                self._write_json_atomic(ipath, idx)
        except Exception:
            pass

    def _register_paste(self, collection, book_id, title, count, duration, engine_label="Edge TTS",
                        mode="text", qa_count=0):
        """把新粘贴登记进 data/sources.json 的对应来源（我的粘贴 / 复习卡）；最新的排最前。"""
        meta = PASTE_COLLECTIONS.get(collection) or PASTE_COLLECTIONS["drafts"]
        spath = os.path.join(ROOT, "data", "sources.json")
        with open(spath, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            doc = {"v": 1, "sources": []}
        srcs = doc.setdefault("sources", [])
        src = next((x for x in srcs if x.get("id") == collection), None)
        if src is None:
            src = {"id": collection, "title": meta["title"], "kind": "course", "books": []}
            srcs.append(src)
        books = [b for b in (src.get("books") or []) if b.get("id") != book_id]
        if mode == "cards" and qa_count:
            note = "%s 问答卡片 · %d 问 · %s 句 · %s" % (
                engine_label, qa_count, count, self._fmt_secs(duration))
        else:
            note = "%s 粘贴生成 · %s 句 · %s" % (engine_label, count, self._fmt_secs(duration))
        entry = {
            "id": book_id,
            "title": title,
            "index": "data/%s/index.json" % book_id,
            "note": note,
        }
        src["books"] = [entry] + books
        self._write_json(spath, os.path.join(ROOT, "data", "sources.prev.json"), doc)

    def _handle_llm_config(self, body):
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        cfg = load_llm_config()

        # 新格式：{active:{provider,model}, auto_fallback:bool, providers:{name:{api_key,base_url}}}
        if "active" in body:
            act = body.get("active")
            if not isinstance(act, dict) or not _model_spec(act.get("provider"), act.get("model")):
                return self._reply_json(400, {"ok": False, "error": "未知的模型，请重新选择"})
            cfg["active"] = {"provider": act["provider"], "model": act["model"]}
        if isinstance(body.get("auto_fallback"), bool):
            cfg["auto_fallback"] = body["auto_fallback"]

        prov_patch = body.get("providers") if isinstance(body.get("providers"), dict) else {}
        clear_list = body.get("clear_keys") if isinstance(body.get("clear_keys"), list) else []
        for name in LLM_PROVIDERS:
            patch = prov_patch.get(name) if isinstance(prov_patch.get(name), dict) else {}
            if (isinstance(body.get("clear_key"), str) and body.get("clear_key") == name) or (name in clear_list):
                cfg["providers"][name]["api_key"] = ""
            if isinstance(patch.get("api_key"), str) and patch["api_key"].strip():
                cfg["providers"][name]["api_key"] = patch["api_key"].strip()
            if isinstance(patch.get("base_url"), str) and patch["base_url"].strip():
                url = patch["base_url"].strip()[:200]
                if not (url.startswith("http://") or url.startswith("https://")):
                    return self._reply_json(400, {"ok": False, "error": "接口地址要以 http:// 或 https:// 开头"})
                cfg["providers"][name]["base_url"] = url.rstrip("/")
            if isinstance(patch.get("workspace_id"), str):
                ws = patch["workspace_id"].strip()[:120]
                if ws and not re.match(r"^[A-Za-z0-9_-]+$", ws):
                    return self._reply_json(400, {"ok": False, "error": "业务空间 ID 只能包含字母、数字、下划线和短横线"})
                cfg["providers"][name]["workspace_id"] = ws

        # 兼容旧的 DeepSeek 单模型提交方式
        if "api_key" in body and isinstance(body.get("api_key"), str) and body["api_key"].strip():
            cfg["providers"]["deepseek"]["api_key"] = body["api_key"].strip()
        if "model" in body and isinstance(body.get("model"), str) and _model_spec("deepseek", body["model"].strip()):
            cfg["active"] = {"provider": "deepseek", "model": body["model"].strip()}

        try:
            save_llm_config(cfg)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "保存配置失败：%s" % e})
        return self._reply_json(200, llm_public(cfg))

    def _handle_auto_sections(self, body):
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        book = self._safe_book(body.get("book"))
        if not book:
            return self._reply_json(400, {"ok": False, "error": "bad book"})
        try:
            ch = int(body.get("chapter"))
        except (TypeError, ValueError):
            return self._reply_json(400, {"ok": False, "error": "bad chapter"})
        if ch < 1:
            return self._reply_json(400, {"ok": False, "error": "bad chapter"})

        idx_path = os.path.join(ROOT, "data", *book.split("/"), "index.json")
        try:
            with open(idx_path, encoding="utf-8") as f:
                idx = json.load(f)
            meta = next((c for c in (idx.get("chapters") or []) if int(c.get("chapter") or 0) == ch), None)
            if not meta:
                raise ValueError("找不到这一章")
            data_rel = str(meta.get("data") or "")
            data_path = os.path.realpath(os.path.join(ROOT, data_rel))
            if not data_path.startswith(os.path.realpath(ROOT) + os.sep) or not os.path.isfile(data_path):
                raise ValueError("找不到这一章的句子文件")
            with open(data_path, encoding="utf-8") as f:
                chdoc = json.load(f)
            segs = chdoc.get("segments")
            if not isinstance(segs, list) or not segs:
                raise ValueError("这一章没有句子数据")
        except Exception as e:
            return self._reply_json(400, {"ok": False, "error": "读章节失败：%s" % e})

        qa_path, qa_prev = self._book_path("qa", book)
        qa_doc = self._read_qa(qa_path)
        cur = qa_doc.get("chapters", {}).get(str(ch)) if isinstance(qa_doc.get("chapters"), dict) else None
        existing = cur.get("items") if isinstance(cur, dict) and isinstance(cur.get("items"), list) else []
        if existing and not body.get("force"):
            return self._reply_json(409, {
                "ok": False, "code": "exists", "count": len(existing),
                "error": "这一章已经有 %d 条问答，重新分节会覆盖它们。" % len(existing),
            })

        cfg = load_llm_config()
        title = str((cur or {}).get("title") or meta.get("title") or idx.get("title") or book)
        try:
            items, rec, prov, model, attempts = sections_with_fallback(
                segs, title, cfg, meta={"book": book, "chapter": ch})
        except LLMAttemptError as e:
            payload = {"ok": False, "code": e.code or "llm_failed", "error": e.friendly}
            if getattr(e, "attempts", None):
                payload["attempts"] = e.attempts
            code = 400 if e.code == "no_key" else 502
            return self._reply_json(code, payload)

        chapters = qa_doc.setdefault("chapters", {})
        chapters[str(ch)] = {"title": title, "items": items}
        qa_doc["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        try:
            self._write_json(qa_path, qa_prev, qa_doc)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "写入 qa.json 失败：%s" % e})
        active = cfg.get("active") or {}
        fallback_used = bool(attempts and (prov, model) != (active.get("provider"), active.get("model")))
        return self._reply_json(200, {
            "ok": True, "book": book, "chapter": ch, "count": len(items),
            "items": items,
            "provider": prov, "provider_label": _provider_label(prov),
            "model": model, "model_label": _model_label(prov, model),
            "usage": rec, "attempts": attempts, "fallback_used": fallback_used,
        })

    def _handle_paste_delete(self, body):
        """删除一条粘贴记录：只允许删 PASTE_COLLECTIONS 里的收藏夹下的，文件和登记一起清掉。"""
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        book = self._safe_book(body.get("book"))
        bucket = None
        for name in PASTE_COLLECTIONS:
            if book and book.startswith(name + "/") and "/" not in book[len(name) + 1:]:
                bucket = name
                break
        if not bucket:
            return self._reply_json(400, {"ok": False, "error": "只能删除收藏夹里的粘贴条目"})
        slug = book.split("/", 1)[1]

        spath = os.path.join(ROOT, "data", "sources.json")
        try:
            with open(spath, encoding="utf-8") as f:
                doc = json.load(f)
            srcs = doc.get("sources") if isinstance(doc, dict) else None
            if isinstance(srcs, list):
                src = next((x for x in srcs if isinstance(x, dict) and x.get("id") == bucket), None)
                if src:
                    kept = [b for b in (src.get("books") or []) if (b or {}).get("id") != book]
                    src["books"] = kept
                    # 复习卡来源即使空了也保留，页面还在原地等下次粘贴；我的粘贴空了就移除（沿用旧行为）
                    if not kept and bucket not in PASTE_KEEP_WHEN_EMPTY:
                        doc["sources"] = [x for x in srcs if x is not src]
                self._write_json(spath, os.path.join(ROOT, "data", "sources.prev.json"), doc)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "更新 sources.json 失败：%s" % e})

        data_dir = os.path.join(ROOT, "data", bucket, slug)
        audio_path = os.path.join(ROOT, "audio", bucket, slug + ".mp3")
        try:
            if os.path.isdir(data_dir):
                shutil.rmtree(data_dir)
            if os.path.isfile(audio_path):
                os.remove(audio_path)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "删文件失败：%s" % e})
        return self._reply_json(200, {"ok": True, "book": book})

    def _handle_rename_title(self, body):
        """修改一条粘贴生成内容的标题：只改显示用的 title，不动文件夹名、MP3 文件名和正文。"""
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        title = re.sub(r"\s+", " ", str(body.get("title") or "")).strip()
        if not title:
            return self._reply_json(400, {"ok": False, "error": "标题不能为空"})
        if len(title) > 120:
            return self._reply_json(400, {"ok": False, "error": "标题最多 120 个字"})
        book = self._safe_book(body.get("book"))
        bucket = None
        for name in PASTE_COLLECTIONS:
            if book and book.startswith(name + "/") and "/" not in book[len(name) + 1:]:
                bucket = name
                break
        if not bucket:
            return self._reply_json(400, {"ok": False, "error": "只能修改收藏夹里的粘贴条目"})
        slug = book.split("/", 1)[1]
        ddir = os.path.join(ROOT, "data", bucket, slug)
        ipath = os.path.join(ddir, "index.json")
        if not os.path.isfile(ipath):
            return self._reply_json(404, {"ok": False, "error": "找不到这条内容的标题文件"})

        try:
            with open(ipath, encoding="utf-8") as f:
                idx = json.load(f)
            if not isinstance(idx, dict):
                return self._reply_json(500, {"ok": False, "error": "index.json 格式不对"})
            old_title = str(idx.get("title") or "").strip()
            idx["title"] = title
            chapters = idx.get("chapters") if isinstance(idx.get("chapters"), list) else []
            for ch in chapters:
                if not isinstance(ch, dict):
                    continue
                try:
                    ch_no = int(ch.get("chapter") or 0)
                except (TypeError, ValueError):
                    ch_no = 0
                if ch_no == 1 or str(ch.get("title") or "") == old_title:
                    ch["title"] = title
            self._write_json_atomic(ipath, idx)

            # 同步每章句子文件里的 meta.title（第一章 / 原来跟书名同名的章节）
            for ch in chapters:
                data_rel = ch.get("data") if isinstance(ch, dict) else ""
                if not data_rel:
                    continue
                dpath = os.path.join(ROOT, data_rel)
                if not os.path.isfile(dpath):
                    continue
                try:
                    with open(dpath, encoding="utf-8") as f:
                        doc = json.load(f)
                    meta = doc.get("meta")
                    if isinstance(meta, dict):
                        try:
                            ch_no = int(meta.get("chapter") or ch.get("chapter") or 0)
                        except (TypeError, ValueError):
                            ch_no = 0
                        if ch_no == 1 or str(meta.get("title") or "") == old_title:
                            meta["title"] = title
                            self._write_json_atomic(dpath, doc)
                except Exception:
                    continue

            # 问答清单里也用章节标题，跟着改
            qpath = os.path.join(ddir, "qa.json")
            if os.path.isfile(qpath):
                try:
                    with open(qpath, encoding="utf-8") as f:
                        qa = json.load(f)
                    if isinstance(qa, dict) and isinstance(qa.get("chapters"), dict):
                        for key, entry in qa["chapters"].items():
                            if isinstance(entry, dict) and (str(key) == "1" or str(entry.get("title") or "") == old_title):
                                entry["title"] = title
                        qa["updatedAt"] = datetime.now(BJ_TZ).isoformat(timespec="seconds")
                        self._write_json_atomic(qpath, qa)
                except Exception:
                    pass

            # sources.json 里书名也同步更新
            spath = os.path.join(ROOT, "data", "sources.json")
            try:
                with open(spath, encoding="utf-8") as f:
                    sdoc = json.load(f)
                srcs = sdoc.get("sources") if isinstance(sdoc, dict) else None
                if isinstance(srcs, list):
                    for src in srcs:
                        if not isinstance(src, dict) or src.get("id") != bucket:
                            continue
                        for b in (src.get("books") or []):
                            if isinstance(b, dict) and b.get("id") == book:
                                b["title"] = title
                        self._write_json(spath, os.path.join(ROOT, "data", "sources.prev.json"), sdoc)
                        break
            except Exception:
                pass
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "保存标题失败：%s" % e})
        return self._reply_json(200, {"ok": True, "book": book, "title": title})

    def do_POST(self):
        self._sent = None
        parsed = urlparse(self.path)
        ep = parsed.path.rstrip("/")
        if ep not in ("/api/notes", "/api/srs", "/api/qa", "/api/bailian-decision",
                      "/api/paste", "/api/paste-delete", "/api/rename-title", "/api/llm-config", "/api/auto-sections"):
            return self._reply_json(404, {"ok": False, "error": "no such endpoint"})

        if ep in ("/api/paste", "/api/paste-delete", "/api/rename-title", "/api/llm-config", "/api/auto-sections"):
            body = self._read_json_body()
            if body is None:
                return
            if ep == "/api/paste":
                return self._handle_paste(body)
            if ep == "/api/paste-delete":
                return self._handle_paste_delete(body)
            if ep == "/api/rename-title":
                return self._handle_rename_title(body)
            if ep == "/api/llm-config":
                return self._handle_llm_config(body)
            return self._handle_auto_sections(body)

        if ep == "/api/bailian-decision":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._reply_json(411, {"ok": False, "error": "need Content-Length"})
            if length <= 0 or length > self.MAX_BODY:
                return self._reply_json(413, {"ok": False, "error": "empty or too large body"})
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception as e:
                return self._reply_json(400, {"ok": False, "error": "bad json: %s" % e})
            return self._handle_bailian_decision(body)

        book = self._safe_book((parse_qs(parsed.query).get("book") or [""])[0])
        if not book:
            return self._reply_json(400, {"ok": False, "error": "bad book"})

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._reply_json(411, {"ok": False, "error": "need Content-Length"})
        if length <= 0:
            return self._reply_json(411, {"ok": False, "error": "empty body"})
        if length > self.MAX_BODY:
            return self._reply_json(413, {"ok": False, "error": "body too large"})

        raw = self.rfile.read(length)
        try:
            doc = json.loads(raw.decode("utf-8"))
        except Exception as e:
            return self._reply_json(400, {"ok": False, "error": "bad json: %s" % e})

        kind = {"/api/notes": "notes", "/api/srs": "srs", "/api/qa": "qa"}[ep]
        if kind == "notes":
            if not isinstance(doc, dict) or not isinstance(doc.get("entries"), dict):
                return self._reply_json(400, {"ok": False, "error": "need {entries:{}}"})
            todo = ("entries", len(doc["entries"]))
        elif kind == "qa":
            if not isinstance(doc, dict) or not isinstance(doc.get("chapters"), dict):
                return self._reply_json(400, {"ok": False, "error": "need {chapters:{}}"})
            doc["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            todo = ("chapters", len(doc["chapters"]))
        else:
            if not isinstance(doc, dict) or not isinstance(doc.get("cards"), dict):
                return self._reply_json(400, {"ok": False, "error": "need {cards:{}}"})
            doc["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            todo = ("cards", len(doc["cards"]))

        path, prev = self._book_path(kind, book)
        try:
            self._write_json(path, prev, doc)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "write failed: %s" % e})

        return self._reply_json(200, {"ok": True, todo[0]: todo[1]})

    # ---------- 日志：只报错误，正常请求不刷屏 ----------
    def log_message(self, fmt, *args):
        msg = fmt % args
        if " 200 " in msg or " 206 " in msg or " 304 " in msg:
            return
        if "favicon" in msg:
            return
        # 浏览器把连接晾在那儿超过 5 秒，http.server 自己会喊一句
        # "Request timed out: TimeoutError('timed out')"，然后正常断开。
        # 这是设计内的事，不是错误，别往终端上刷。
        if "Request timed out" in msg or " 408 " in msg:
            return
        sys.stderr.write("  ! " + msg + "\n")


def main():
    os.chdir(ROOT)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("  EchoRead 已启动：http://localhost:%d" % PORT, flush=True)
    if HOST == "0.0.0.0":
        ip = lan_ip()
        if ip:
            print("  手机 / pad（同一个 Wi-Fi）：http://%s:%d" % (ip, PORT), flush=True)
        else:
            print("  手机 / pad：用本机的局域网地址 + 端口 %d" % PORT, flush=True)
    print("  根目录：%s" % ROOT, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  已停止。", flush=True)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
