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

        done = lambda text: (out({"content": text}), out({}, "stop"), self.wfile.write(b"data: [DONE]\n\n"))
        turn = body["messages"][max((i for i, m in enumerate(body["messages"]) if m["role"] == "user"), default=0):]
        heard = [str(m["content"]) for m in turn if m["role"] == "tool"]
        def spot(kind, name):
            """마지막으로 읽은 화면에 있는 것의 번호."""
            found = re.findall(r"\[(\d+)\] " + kind + " '" + re.escape(name) + "'", heard[-1]); return {"ref": int(found[-1]) if found else 0, "name": name}
        # 로그인 저장 카드: 로그인해 <주소>. 사이트 없이는 '볼트 열어'
        if asked == "볼트 열어":
            if not heard: return call("vault_ask_login", {})
            return done("저장했습니다." if "직접 적어" in heard[-1] else "저장하지 않았습니다.")
        if asked.startswith("로그인해 https://shop.example"):
            print(json.dumps({"heard": [t[:900] for t in heard]}, ensure_ascii=False), flush=True)
            if not heard: return call("browser_visit", {"url": asked.split()[1]})
            again = re.search(r'"item_id": ?"([^"]+)"', heard[-1]) if "틀렸습니다" in heard[-1] else None
            if len(heard) == 1 or again:
                steps = [{"action": "fill_vault", **spot("field", "아이디"), "field": "username"}, {"action": "fill_vault", **spot("password", "비밀번호"), "field": "password"}, {"action": "click", **spot("button", "로그인")}]
                return call("browser_ask_login", {"steps": steps, **({"item_id": again[1]} if again else {})})
            return done("로그인했습니다." if "환영합니다" in heard[-1] else "저장만 했습니다." if "아직 칸에 넣지 않았습니다" in heard[-1] else "로그인하지 않았습니다.")
        # 승인 카드에 적히는 글: 주문해 <주소>
        if asked.startswith("주문해 https://shop.example"):
            print(json.dumps({"heard": [t[:900] for t in heard]}, ensure_ascii=False), flush=True)
            if not heard: return call("browser_visit", {"url": asked.split()[1]})
            if len(heard) == 1: return call("browser_act", {"site": "shop.example", "steps": [{"action": "fill", **spot("field", "받는 사람"), "text": "김시험"}, {"action": "click", **spot("button", "결제하기")}]})
            return done("주문했습니다." if "주문을 받았습니다" in heard[-1] else "주문하지 않았습니다.")
        # 시험 가게를 열고 사용자에게 넘긴 뒤, 돌아온 화면에 있는 이름을 읽는다.
        shop = re.search(r"https://shop\.example\S*", asked)
        if shop:
            last = max(i for i, m in enumerate(body["messages"]) if m["role"] == "user")
            tools = [str(m["content"]) for m in body["messages"][last:] if m["role"] == "tool"]
            print(json.dumps({"tools": [t[:300] for t in tools]}, ensure_ascii=False), flush=True)
            if not tools: return call("browser_visit", {"url": shop[0]})
            if len(tools) == 1: return call("browser_ask_user", {"reason": "로그인 버튼까지 눌러 주세요"})
            out({"content": "로그인을 확인했습니다" if "환영합니다" in tools[-1] else "로그인하지 않았습니다"}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n"); return
        # 일을 맡긴다: 맡겨|제목|지시. 맡은 쪽은 한 걸음에 6초(지시에 '길게'가 있으면 16초)씩 여덟 번 찾는다.
        handed = re.match(r"맡겨\|([^|]+)\|(.+)", asked)
        if handed:
            if not any(m["role"] == "tool" for m in turn): return call("start_background_job", {"title": handed[1], "instructions": handed[2]})
            return done("시작했습니다.")
        job_of = re.match(r"\[일\] (.+)", asked)
        if job_of and "forget|" not in asked:
            step = sum(m["role"] == "tool" for m in turn)
            if step < 8: time.sleep(16 if "길게" in job_of[1] else 6); return call("memory_search", {"question": f"{job_of[1]} {step + 1}번째 후보", "query": f"후보{step + 1}"})
            return done(f"조사 결과입니다: {job_of[1]}")
        if asked.startswith("think"): time.sleep(25); return done("생각 끝에 한 답입니다.")
        # 워드나 파워포인트를 만든다: make|이름.docx
        made = re.match(r"make\|(.+\.(?:docx|pptx))$", asked)
        if made:
            if any(m["role"] == "tool" for m in turn): return done("안건 셋을 담았습니다.")
            deck = made[1].endswith("pptx"); rows = "\n".join(f"| {i}번 안건 | {i * 1200}원 |" for i in range(1, 4))
            return call("create_file", {"name": made[1], "content": "# 봄 나들이 준비\n\n" + ("## 안건\n\n" if deck else "") + f"| 안건 | 비용 |\n|---|---|\n{rows}\n\n" + ("## 다음\n\n- 버스 예약\n- 도시락 고르기\n\n메모: 비 소식을 먼저 말한다" if deck else "1. 버스 예약\n2. 도시락 고르기")})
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
