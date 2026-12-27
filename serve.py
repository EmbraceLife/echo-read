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

# ---------- 粘贴生成（Edge TTS → MP3 + 句级时间轴） ----------
# Edge TTS 的 Python 包装在 voice_sprout 用过的 py312 环境里；EchoRead 自己的
# 服务进程只依赖标准库，所以合成用子进程跑 tools/paste_tts.py 完成。
PASTE_PY_DEFAULT = "/Users/Natsume/mambaforge/envs/py312/bin/python3"
PASTE_VOICES = {
    "auto",
    "zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural",
    "en-US-AriaNeural", "en-US-GuyNeural", "en-US-EmmaNeural",
}
PASTE_MAX_CHARS = 30000          # 清洗前上限（清洗后 2 万字，防止一下贴一本书）
PASTE_TIMEOUT = 900              # 秒；超长文本联网合成最多等 15 分钟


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
            return self._reply_json(400, {"ok": False, "error": "文字太长了（上限约 2 万字），请分两段粘贴。"})
        voice = str(body.get("voice") or "auto").strip()
        if voice not in PASTE_VOICES:
            voice = "auto"
        try:
            rate = float(body.get("rate") or 1.0)
        except (TypeError, ValueError):
            rate = 1.0
        rate = max(0.5, min(1.5, round(rate, 2)))
        title = str(body.get("title") or "").strip()[:80]

        # 草稿编号：时间戳；同一秒撞了就加 -2、-3……
        base = time.strftime("%Y%m%d-%H%M%S")
        slug = base
        n = 2
        while (os.path.exists(os.path.join(ROOT, "data", "drafts", slug)) or
               os.path.exists(os.path.join(ROOT, "audio", "drafts", slug + ".mp3"))):
            slug = "%s-%d" % (base, n)
            n += 1

        script = os.path.join(ROOT, "tools", "paste_tts.py")
        if not os.path.isfile(script):
            return self._reply_json(500, {"ok": False, "error": "找不到 tools/paste_tts.py"})
        cmd = [self._paste_python(), script, "--root", ROOT, "--slug", slug,
               "--title", title, "--voice", voice, "--rate", str(rate)]
        try:
            proc = subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=PASTE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return self._reply_json(504, {"ok": False, "error": "合成超时了（超过 15 分钟），请把文字拆短一点再试。"})
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "启动合成进程失败：%s" % e})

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
            return self._reply_json(500, {"ok": False, "error": err})

        book_id = res.get("book")
        if not self._safe_book(book_id) or not book_id.startswith("drafts/"):
            return self._reply_json(500, {"ok": False, "error": "合成结果编号不合法"})
        try:
            self._register_draft(book_id, res.get("title") or "粘贴朗读",
                                 res.get("count") or 0, res.get("duration") or 0)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "登记到 sources.json 失败：%s" % e})
        res["ok"] = True
        res["source"] = "drafts"
        return self._reply_json(200, res)

    def _register_draft(self, book_id, title, count, duration):
        """把新草稿登记进 data/sources.json 的「我的粘贴」来源；最新的排最前。"""
        spath = os.path.join(ROOT, "data", "sources.json")
        with open(spath, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            doc = {"v": 1, "sources": []}
        srcs = doc.setdefault("sources", [])
        src = next((x for x in srcs if x.get("id") == "drafts"), None)
        if src is None:
            src = {"id": "drafts", "title": "我的粘贴", "kind": "course", "books": []}
            srcs.append(src)
        books = [b for b in (src.get("books") or []) if b.get("id") != book_id]
        note = "Edge TTS 粘贴生成 · %s 句 · %s" % (count, self._fmt_secs(duration))
        entry = {
            "id": book_id,
            "title": title,
            "index": "data/%s/index.json" % book_id,
            "note": note,
        }
        src["books"] = [entry] + books
        self._write_json(spath, os.path.join(ROOT, "data", "sources.prev.json"), doc)

    def _handle_paste_delete(self, body):
        """删除一条粘贴草稿：只允许删 drafts/ 下的，文件和登记一起清掉。"""
        if not isinstance(body, dict):
            return self._reply_json(400, {"ok": False, "error": "bad request"})
        book = self._safe_book(body.get("book"))
        if not book or not book.startswith("drafts/") or "/" in book[len("drafts/"):]:
            return self._reply_json(400, {"ok": False, "error": "只能删除「我的粘贴」里的草稿"})
        slug = book.split("/", 1)[1]

        spath = os.path.join(ROOT, "data", "sources.json")
        try:
            with open(spath, encoding="utf-8") as f:
                doc = json.load(f)
            srcs = doc.get("sources") if isinstance(doc, dict) else None
            if isinstance(srcs, list):
                src = next((x for x in srcs if isinstance(x, dict) and x.get("id") == "drafts"), None)
                if src:
                    kept = [b for b in (src.get("books") or []) if (b or {}).get("id") != book]
                    src["books"] = kept
                    if not kept:
                        doc["sources"] = [x for x in srcs if x is not src]
                self._write_json(spath, os.path.join(ROOT, "data", "sources.prev.json"), doc)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "更新 sources.json 失败：%s" % e})

        data_dir = os.path.join(ROOT, "data", "drafts", slug)
        audio_path = os.path.join(ROOT, "audio", "drafts", slug + ".mp3")
        try:
            if os.path.isdir(data_dir):
                shutil.rmtree(data_dir)
            if os.path.isfile(audio_path):
                os.remove(audio_path)
        except Exception as e:
            return self._reply_json(500, {"ok": False, "error": "删文件失败：%s" % e})
        return self._reply_json(200, {"ok": True, "book": book})

    def do_POST(self):
        self._sent = None
        parsed = urlparse(self.path)
        ep = parsed.path.rstrip("/")
        if ep not in ("/api/notes", "/api/srs", "/api/qa", "/api/bailian-decision",
                      "/api/paste", "/api/paste-delete"):
            return self._reply_json(404, {"ok": False, "error": "no such endpoint"})

        if ep in ("/api/paste", "/api/paste-delete"):
            body = self._read_json_body()
            if body is None:
                return
            if ep == "/api/paste":
                return self._handle_paste(body)
            return self._handle_paste_delete(body)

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
