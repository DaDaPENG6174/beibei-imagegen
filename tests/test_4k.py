# 4K 生图服务端测试：用本地假上游，验证每类请求实际带的 Key / 模型 / 尺寸。不产生真实调用。
import base64, io, json, os, sys, tempfile, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
from PIL import Image

KEY, KEY4K = "sk-normal-key", "sk-4k-key"
DEFAULT_MODEL_4K = None   # 启动时记录 server 里配置的默认 4K 模型名
log = []   # 假上游收到的请求：(路径, Authorization, model, size)
LAST_JSON = {}    # 最近一次 JSON 请求体（/images/generations、chat/completions）
LAST_FIELDS = {}  # 最近一次 multipart 字段（/images/edits）

def tiny_png(color=(10, 20, 30), size=(64, 96)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); return b.getvalue()

class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        log.append((self.path, self.headers.get("Authorization"), None, None))
        self._reply({"data": [{"id": server.MODEL}]})
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        model = size = None
        if self.path.endswith("/chat/completions"):
            model = json.loads(raw).get("model")
            log.append((self.path, self.headers.get("Authorization"), model, None))
            return self._reply({"choices": [{"message": {"content": '{"match": true, "issues": []}'}}]})
        if "json" in (self.headers.get("Content-Type") or ""):
            j = json.loads(raw); model, size = j.get("model"), j.get("size")
            LAST_JSON.clear(); LAST_JSON.update(j)
        else:
            _, _ = None, None
            fields, _files = server.parse_multipart(raw, self.headers["Content-Type"].split("boundary=")[1])
            model, size = fields.get("model"), fields.get("size")
            LAST_FIELDS.clear(); LAST_FIELDS.update(fields)
        log.append((self.path, self.headers.get("Authorization"), model, size))
        self._reply({"data": [{"b64_json": base64.b64encode(tiny_png((200, 160, 80), (64, 96))).decode()}]})
    def _reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
threading.Thread(target=up.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp()
server.CONFIG_FILE = os.path.join(tmp, "config.json")
server.API_BASE = "http://127.0.0.1:%d" % up.server_address[1]
server.API_KEY, server.MODEL, server.VISION_MODEL = KEY, "img-model", "vision-model"
DEFAULT_MODEL_4K = server.MODEL_4K          # 记录默认 4K 模型（官方指南指定 gpt-image-2.5-sunburst）
server.API_KEY_4K, server.MODEL_4K = "", ""

app = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=app.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % app.server_address[1]

def post(path, fields, files=()):
    body, ctype = server.build_multipart(fields, list(files))
    req = urllib.request.Request(base + path, data=body, headers={"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

def post_json(path, obj):
    req = urllib.request.Request(base + path, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

IMG = ("image", "p.png", "image/png", tiny_png())
GEN = {"prompt": "p", "size": "1024x1536"}

# 1) 普通生图：用原本的 Key / 模型 / 普通尺寸
log.clear(); st, d = post("/api/generate", dict(GEN, tier="normal"), [IMG])
check("normal generate ok", st == 200 and d["tier"] == "normal")
check("normal uses original key/model/size", log[-1][1:] == ("Bearer " + KEY, "img-model", "1024x1536"))
check("normal edits carry no quality/output_format fields", "quality" not in LAST_FIELDS and "output_format" not in LAST_FIELDS)

# 2) 没有 tier 字段（旧页面）：当作普通生图
log.clear(); st, d = post("/api/generate", GEN, [IMG])
check("missing tier = normal", st == 200 and log[-1][1] == "Bearer " + KEY)

# 3) 选了 4K 但没有 4K Key：400 + 明确提示，且不会调用上游
log.clear(); st, d = post("/api/generate", dict(GEN, tier="4k"), [IMG])
check("4k without key -> 400 need_4k_key", st == 400 and d.get("code") == "need_4k_key")
check("message says where to configure", "设置" in d["error"] and "API Key（4K生图模型）" in d["error"])
check("no upstream call when key missing", log == [])

# 4) 通过页面接口保存 4K Key（不动原 Key、保留 config.json 里的其他项）
with open(server.CONFIG_FILE, "w", encoding="utf-8") as f: json.dump({"port": 8800, "model_4k": ""}, f)
st, d = post_json("/api/config", {"api_base": server.API_BASE, "api_key": "", "model": "img-model",
                                  "vision_model": "vision-model", "api_key_4k": KEY4K})
saved = json.load(open(server.CONFIG_FILE, encoding="utf-8"))
check("config save ok + reports has_key_4k", st == 200 and d["has_key_4k"] is True)
check("4k key saved, main key untouched, port kept", saved.get("api_key_4k") == KEY4K and saved.get("api_key") == KEY and saved.get("port") == 8800)
st, c = 200, json.loads(urllib.request.urlopen(base + "/api/config").read())
check("GET /api/config exposes has_key_4k but never the keys", c["has_key_4k"] is True and KEY4K not in json.dumps(c) and KEY not in json.dumps(c))

# 5) 4K 生成（带参考图 → /images/edits）：4K Key、4K 尺寸（页面传的 size 被忽略）
log.clear(); st, d = post("/api/generate", dict(GEN, tier="4k"), [IMG])
check("4k generate ok", st == 200 and d["tier"] == "4k" and d["size"] == server.SIZE_4K)
check("4k uses 4k key + same model + 4k size", log[-1][0].endswith("/images/edits") and log[-1][1:] == ("Bearer " + KEY4K, "img-model", server.SIZE_4K))
check("4k edits carry quality=high and output_format=png", LAST_FIELDS.get("quality") == "high" and LAST_FIELDS.get("output_format") == "png")

# 6) 4K 生成（无参考图 → /images/generations）
log.clear(); st, d = post("/api/generate", dict(GEN, tier="4k"), [])
check("4k text-to-image uses 4k key", st == 200 and log[-1][0].endswith("/images/generations") and log[-1][1] == "Bearer " + KEY4K and log[-1][3] == server.SIZE_4K)
check("4k generations body has quality=high / output_format=png / n=1", LAST_JSON.get("quality") == "high" and LAST_JSON.get("output_format") == "png" and LAST_JSON.get("n") == 1)

# 7) 看图类请求永远用原本的 Key 和看图模型，即使页面选了 4K
log.clear(); st, d = post("/api/check", {"view": "front"}, [("image", "a.png", "image/png", tiny_png()), ("generated", "b.png", "image/png", tiny_png())])
check("vision check uses original key + vision model", st == 200 and log[-1][1:3] == ("Bearer " + KEY, "vision-model"))
log.clear(); h = json.loads(urllib.request.urlopen(base + "/api/health").read())
check("health check uses original key", log and log[-1][1] == "Bearer " + KEY)

# 8) 区域重制：4K 用 4K Key；没有 4K Key 时同样提示
def inpaint(tier):
    m = Image.new("RGBA", (64, 96), (0, 0, 0, 255))
    for x in range(20, 40):
        for y in range(30, 60): m.putpixel((x, y), (0, 0, 0, 0))
    b = io.BytesIO(); m.save(b, "PNG")
    return post("/api/inpaint", {"prompt": "fix", "size": "1024x1536", "tier": tier},
                [("base", "c.png", "image/png", tiny_png()), ("marked", "m.png", "image/png", tiny_png()),
                 ("reference", "r.png", "image/png", tiny_png()), ("mask", "k.png", "image/png", b.getvalue())])
log.clear(); st, d = inpaint("4k")
check("4k inpaint uses 4k key", st == 200 and log[0][1] == "Bearer " + KEY4K)
log.clear(); st, d = inpaint("normal")
check("normal inpaint uses original key", st == 200 and log[0][1] == "Bearer " + KEY)
saved_key = server.API_KEY_4K; server.API_KEY_4K = ""
log.clear(); st, d = inpaint("4k")
check("4k inpaint without key -> 400, no upstream call", st == 400 and d.get("code") == "need_4k_key" and log == [])
server.API_KEY_4K = saved_key

# 9) 可选的 4K 模型名只影响生图，不影响看图
server.MODEL_4K = "img-model-4k"
log.clear(); post("/api/generate", dict(GEN, tier="4k"), [IMG]); m4 = log[-1][2]
log.clear(); post("/api/generate", dict(GEN, tier="normal"), [IMG]); mn = log[-1][2]
check("optional model_4k applies to 4k only", (m4, mn) == ("img-model-4k", "img-model"))
server.MODEL_4K = ""

# 10) 清除 4K Key
st, d = post_json("/api/config", {"api_base": server.API_BASE, "api_key": "", "model": "img-model",
                                  "vision_model": "vision-model", "clear_key_4k": True})
check("clear 4k key", st == 200 and d["has_key_4k"] is False and "api_key_4k" not in json.load(open(server.CONFIG_FILE, encoding="utf-8")))

# 11) 官方指南指定的默认 4K 模型和尺寸
check("default 4K model per guide", DEFAULT_MODEL_4K == "gpt-image-2.5-sunburst")
check("default 4K size per guide", server.SIZE_4K == "2160x3840")
server.MODEL_4K = DEFAULT_MODEL_4K
server.API_KEY_4K = KEY4K      # 第 10 节刚清除了 4K Key，这里恢复后再测默认模型
log.clear(); post("/api/generate", dict(GEN, tier="4k"), [IMG])
check("4k uses the guide's model name by default", log[-1][2] == "gpt-image-2.5-sunburst")
server.MODEL_4K = ""

app.shutdown(); up.shutdown()
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
