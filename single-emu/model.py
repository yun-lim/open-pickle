"""Scratch: 정해 둔 답을 주는 가짜 모델 서버."""
import json, re, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        asked = next((m["content"] for m in reversed(body["messages"]) if m["role"] == "user" and isinstance(m["content"], str)), "")
        print(json.dumps({"asked": asked[-200:]}, ensure_ascii=False), flush=True)
        asked = asked.strip().splitlines()[-1] if asked.strip() else ""
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Connection", "close"); self.end_headers()

        def out(delta, end=None):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": end}]}) + "\n\n").encode()); self.wfile.flush()

        job = re.search(r"\[예약:(.+?)\]", asked)
        if job:
            out({"content": f"{job[1]} 결과가 나왔습니다."})
        elif "slow" in asked:
            for i in range(1, 15):
                out({"content": f"{i}번째 문장을 쓰고 있습니다. "}); time.sleep(2.5)
            out({"content": "다 썼습니다."})
        else:
            out({"content": f"받은 글: {asked.strip().splitlines()[-1]}"})
        out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n")


ThreadingHTTPServer(("127.0.0.1", 9000), H).serve_forever()
