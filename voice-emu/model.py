"""Scratch: 앱 시험용 가짜 모델 서버. 말로 물었다는 안내가 왔는지 남기고 정해 둔 답을 준다."""
import json, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
WEATHER = "**내일 오후 3시~6시**에 비가 옵니다 ☔\n\n- 우산을 챙기세요\n- [네이버 날씨](https://search.naver.com/search.naver?query=날씨)에서 더 볼 수 있습니다\n\n근거: https://search.naver.com/search.naver?query=날씨"
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); msgs = body["messages"]
        text = msgs[-1]["content"] if isinstance(msgs[-1]["content"], str) else ""
        print(json.dumps({"spoken": "말로 물었고" in msgs[0]["content"], "text": text.split("\n")[-1]}, ensure_ascii=False), flush=True)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Connection", "close"); self.end_headers()
        def out(delta, end=None): self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": end}]}) + "\n\n").encode()); self.wfile.flush()
        asked = next((m["content"] for m in reversed(msgs) if m["role"] == "user" and isinstance(m["content"], str)), "")
        if msgs[-1]["role"] == "user" and ("찾아봐" in asked or "예약" in asked):
            steps = [{"action": "fill", "ref": 3, "name": "이름", "text": "홍길동"}, {"action": "fill_vault", "ref": 5, "name": "비밀번호", "item_id": "vault_1", "item_label": "네이버", "field": "password"}, {"action": "select", "ref": 6, "name": "인원", "text": "2명"}, {"action": "check", "ref": 7, "name": "개인정보 동의"}, {"action": "click", "ref": 9, "name": "예약하기"}]
            if "낯선" in asked: steps[3] = {"action": "drag", "ref": 7, "name": "지도"}
            name, args = ("browser_act", {"site": "booking.example.com", "steps": steps}) if "예약" in asked else ("current_time", {})
            out({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}); out({}, "tool_calls"); self.wfile.write(b"data: [DONE]\n\n"); return
        if msgs[-1]["role"] == "tool":
            time.sleep(8)
            if "실패" in asked: self.wfile.write(b"data: broken\n\n"); return
        if "slow" in text or "천천히" in text: time.sleep(6)
        said = "이 문장은 길게 읽히는지 보려고 넣은 글입니다. " * 80 if "길게" in text else WEATHER if "날씨" in text or "weather" in text else "네, 알겠습니다."
        out({"content": said}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n")
ThreadingHTTPServer(("127.0.0.1", 9000), H).serve_forever()
