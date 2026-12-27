"""Scratch: 앱 시험용 가짜 모델 서버. 받은 사진 수와 첨부 글을 그대로 답하고, '만들' 이 있으면 파일을 만든다."""
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msgs = body["messages"]; last = msgs[-1]
        def text(m): return m["content"] if isinstance(m["content"], str) else " ".join(p.get("text", "") for p in m["content"])
        def images(m): return 0 if isinstance(m["content"], str) else sum(p["type"] == "image_url" for p in m["content"])
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Connection", "close"); self.end_headers()
        def out(delta, end=None): self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": end}]}) + "\n\n").encode())
        if last["role"] == "user" and "만들" in text(last) or "make" in text(last):
            args = [{"name": "1월 가계부.xlsx", "content": "항목,금액\n월세,600000\n"}, {"name": "장보기 목록.txt", "content": "두부\n우유\n"}]
            out({"tool_calls": [{"index": i, "id": f"c{i}", "function": {"name": "create_file", "arguments": json.dumps(a, ensure_ascii=False)}} for i, a in enumerate(args)]}); out({}, "tool_calls")
        else:
            said = "가계부와 장보기 목록을 만들었습니다." if last["role"] == "tool" else f"사진 {images(last)}장, 글 {len(text(last))}자를 받았습니다."
            print(said, "|", text(last)[:300].replace("\n", " "), flush=True); out({"content": said}); out({}, "stop")
        self.wfile.write(b"data: [DONE]\n\n")
ThreadingHTTPServer(("127.0.0.1", 9000), H).serve_forever()
