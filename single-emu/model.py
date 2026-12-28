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

        def call(name, args):
            out({"tool_calls": [{"index": 0, "id": f"c{len(body['messages'])}", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}); out({}, "tool_calls"); self.wfile.write(b"data: [DONE]\n\n")

        # 시험 가게를 열고 사용자에게 넘긴 뒤, 돌아온 화면에 있는 이름을 읽는다.
        shop = re.search(r"https://shop\.example\S*", asked)
        if shop:
            last = max(i for i, m in enumerate(body["messages"]) if m["role"] == "user")
            tools = [str(m["content"]) for m in body["messages"][last:] if m["role"] == "tool"]
            print(json.dumps({"tools": [t[:300] for t in tools]}, ensure_ascii=False), flush=True)
            if not tools: return call("browser_visit", {"url": shop[0]})
            if len(tools) == 1: return call("browser_ask_user", {"reason": "로그인 버튼까지 눌러 주세요"})
            out({"content": "로그인을 확인했습니다" if "환영합니다" in tools[-1] else "로그인하지 않았습니다"}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n"); return
        # 기억 하나를 지우려고 승인 카드를 띄운다.
        forget = re.search(r"forget\|(\S+?)\|([^|]+)", asked)
        if forget:
            last = max(i for i, m in enumerate(body["messages"]) if m["role"] == "user")
            if not any(m["role"] == "tool" for m in body["messages"][last:]): return call("memory_forget", {"memory_id": forget[1], "content": forget[2].strip()})
            out({"content": "오늘 정리할 것은 하나입니다."}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n"); return
        job = re.search(r"\[예약:(.+?)\]", asked)
        if job:
            out({"content": f"{job[1]} 결과가 나왔습니다." + ("".join(f"\n\n{i}번째 문단입니다. 답이 화면보다 길어지도록 적습니다." for i in range(1, 31)) if job[1].startswith("긴") else "")})
        elif "slow" in asked:
            for i in range(1, 15):
                out({"content": f"{i}번째 문장을 쓰고 있습니다. "}); time.sleep(2.5)
            out({"content": "다 썼습니다."})
        else:
            out({"content": f"받은 글: {asked.strip().splitlines()[-1]}"})
        out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n")


ThreadingHTTPServer(("127.0.0.1", 9000), H).serve_forever()
