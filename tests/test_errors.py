# 上游错误分类测试：402 必须是“余额不足”，不能被当成抽风；真正的 5xx 仍应是抽风。假上游，不产生费用。
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

# 直接测分类函数
msg402 = server._friendly(402, json.dumps({"error": {"message": "upstream: insufficient quota"}}))
check("402 -> 余额/额度说明，不是抽风", "余额不足" in msg402 and "抽风" not in msg402)
check("402 with 'upstream' text still not 抽风", "抽风" not in msg402)
check("402 tells user that retrying does not help", "重试没有用" in msg402)
check("503 is still 抽风", "抽风" in server._friendly(503, ""))
check("502 is still 抽风", "抽风" in server._friendly(502, ""))
check("500 with 'upstream' text is 抽风", "抽风" in server._friendly(500, json.dumps({"error": {"message": "upstream error"}})))
check("500 without upstream text is not 抽风", "抽风" not in server._friendly(500, json.dumps({"error": {"message": "bad thing"}})))
check("insufficient balance message on 400 is recognized", "余额不足" in server._friendly(400, json.dumps({"error": {"message": "insufficient_balance"}})))

# 端到端：假上游返回 402，应用层不重试、直接报余额不足
calls = []
class Up(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        calls.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        b = json.dumps({"error": {"message": "upstream: insufficient quota"}}).encode()
        self.send_response(402); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
server.API_BASE = "http://127.0.0.1:%d" % up.server_address[1]
server.API_KEY = "sk-test"
server.RETRY_PAUSE = 0
data, err, tries = server.call_generate("p", "1024x1024")
check("402 end-to-end: error returned", data is None and err and "余额不足" in err)
check("402 end-to-end: NOT retried (one upstream call)", len(calls) == 1)
up.shutdown()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
