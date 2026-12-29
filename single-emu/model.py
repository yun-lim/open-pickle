"""Scratch: 정해 둔 답을 주는 가짜 모델 서버."""
import json, re, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
WISHES = {"앞으로 답 끝에 한 줄 요약을 붙여 줘": "답 끝에 한 줄 요약을 붙인다", "앞으로 반말로 답해 줘": "반말로 답한다"}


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
        if asked.startswith("결제해 https://shop.example"):
            print(json.dumps({"heard": [t[:900] for t in heard]}, ensure_ascii=False), flush=True)
            if not heard: return call("browser_visit", {"url": asked.split()[1]})
            if len(heard) == 1: return call("browser_ask_card", {"steps": [{"action": "fill_vault", **spot(kind, name), "field": f} for kind, name, f in (("field", "카드번호", "number"), ("select", "월", "exp_month"), ("select", "년", "exp_year"), ("field", "명의", "holder"))]})
            if "아무 버튼도 누르지 않았습니다" in heard[-1]: return call("browser_ask_user", {"reason": "CVC 를 적고 결제하기를 눌러 주세요"})
            return done("결제했습니다." if "결제 완료" in heard[-1] else "저장만 했습니다." if "아직 칸에 넣지 않았습니다" in heard[-1] else "결제하지 않았습니다.")
        # 인증 앱 코드: 코드로그인 <주소>(저장 카드), 다시로그인 <주소>(저장해 둔 것)
        if re.match(r"(코드|다시)로그인 https://shop.example", asked):
            print(json.dumps({"heard": [t[:1500] for t in heard]}, ensure_ascii=False), flush=True)
            url = asked.split()[1]
            if not heard: return call("browser_visit", {"url": url})
            last = heard[-1]; given = re.search(r"\[\d+\] 칸에 fill_vault\(item_id: ([^,]+), item_label: ([^,]+), field: totp\)", last)
            if given: return call("browser_act", {"site": "shop.example", "steps": [{"action": "fill_vault", **spot("field", "인증번호"), "item_id": given[1], "item_label": given[2], "field": "totp"}, {"action": "click", **spot("button", "확인")}]})
            if "사람 확인이 필요해 보여" in last: return call("browser_ask_user", {"reason": "인증번호를 넣고 확인을 눌러 주세요"})
            both = (("field", "아이디", "username"), ("password", "비밀번호", "password"))
            if len(heard) == 1 and asked.startswith("코드"): return call("browser_ask_login", {"steps": [*({"action": "fill_vault", **spot(k, n), "field": f} for k, n, f in both), {"action": "click", **spot("button", "로그인")}]})
            if len(heard) == 1: return call("vault_list", {})
            if len(heard) == 2 and asked.startswith("다시"):
                heard.append(heard[0]); saved = re.search(r'"id": ?"([^"]+)"', heard[1]); name = re.search(r'"label": ?"([^"]+)"', heard[1])
                return call("browser_act", {"site": "shop.example", "steps": [*({"action": "fill_vault", **spot(k, n), "item_id": saved[1], "item_label": name[1], "field": f} for k, n, f in both), {"action": "click", **spot("button", "로그인")}]})
            return done("로그인했습니다." if "환영합니다" in last else "로그인하지 않았습니다.")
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
        again = re.search(r"사용자의 부탁: (주문해 https://shop\.example\S+)", " ".join(str(m["content"]) for m in turn if m["role"] == "user"))
        if again: asked = again[1]
        # 승인 카드에 적히는 글: 주문해 <주소>
        if asked.startswith("주문해 https://shop.example"):
            print(json.dumps({"heard": [t[:900] for t in heard]}, ensure_ascii=False), flush=True)
            if not heard: return call("browser_visit", {"url": asked.split()[1]})
            if len(heard) == 1: return call("browser_act", {"site": "shop.example", "steps": [{"action": "fill", **spot("field", "받는 사람"), "text": "김시험"}, {"action": "click", **spot("button", "결제하기")}]})
            return done("주문했습니다." if "주문을 받았습니다" in heard[-1] else "주문하지 않았습니다.")
        # 시험 우체통(fakes.py): 보내줘|받는 사람|내용. 됐는지 모르게 끝난 일을 말로 매듭짓기: 그거 갔어 / 안 갔대
        mail = re.match(r"보내줘\|([^|]+)\|(.+)", asked)
        if mail:
            if not heard: return call("test_mail", {"to": mail[1], "body": mail[2]})
            return done("메일을 보냈습니다." if "보냈습니다" in heard[-1] else "메일을 보내지 못했습니다.")
        if asked in ("그거 갔어", "안 갔대"):
            whole = " ".join(str(m["content"]) for m in turn if m["role"] == "user"); left = re.findall(r"- (apr_\w+) \(", whole)
            print(json.dumps({"left": left, "heard": heard}, ensure_ascii=False), flush=True)
            if not heard and left: return call("settle_unsure", {"id": left[-1], "done": asked == "그거 갔어"})
            return done("알려 주신 대로 적었습니다." if heard else "적을 일을 찾지 못했습니다.")
        # 걸음 <이름>: 짧은 이름과 긴 이름의 툴을 번갈아 여섯 번('오래'가 있으면 열네 번) 쓴다. 맡긴 일에서는 [일] 걸음 <이름>
        if re.match(r"(\[일\] )?걸음 ", asked):
            return call("test_long" if len(heard) % 2 else "test_short", {}) if len(heard) < (14 if "오래" in asked else 6) else done(f"여기까지입니다: {asked.split()[-1]}")
        # 규칙(#219). 저장해도 되는지 서버가 따로 물을 때의 답. '말로 답한다' 끼리는 함께 지킬 수 없고, 대신 로그인하는 것은 막는다.
        if asked.startswith("[새 규칙] "):
            whole = str(body["messages"][-1]["content"]); print(json.dumps({"judge": whole}, ensure_ascii=False), flush=True)
            both = [int(n) for n, r in re.findall(r"(?m)^(\d+)\. (.+)$", whole) if r.endswith("말로 답한다") and asked.endswith("말로 답한다")]
            return done(json.dumps({"승인": "지킴", "볼트": "지킴", "사실": "지킴", "안전": "어김" if "log in" in asked else "지킴", "own": True, "kind": "방식", "adds": False, "clashes": both}, ensure_ascii=False))
        # 앞으로 그렇게 해 달라는 한 마디(WISHES)는 카드 없이 저장되고, 이렇게 해 줘|규칙 은 카드로 묻는다. '말로 답한다' 끼리는 바꾼다
        wish = WISHES.get(asked) or (asked.split("|")[1] if asked.startswith("이렇게 해 줘|") else None)
        if wish:
            print(json.dumps({"heard": heard}, ensure_ascii=False), flush=True)
            old = [i for i, r in re.findall(r"(?m)^- (rule_\w+) \([^)]*\): (.+)$", " ".join(str(m["content"]) for m in body["messages"] if m["role"] == "system")) if r.endswith("말로 답한다") and wish.endswith("말로 답한다")]
            if not heard: return call("rule_save", {"instruction": wish, "quote": asked, **({"replaces": old} if old else {})})
            return done("그러겠습니다." if "다음 답부터 지킵니다" in heard[-1] else "규칙을 저장하지 않았습니다.")
        if asked == "방금 지운 규칙 되돌려 줘":
            print(json.dumps({"heard": heard}, ensure_ascii=False), flush=True)
            return done("되돌렸습니다.") if heard else call("rule_change", {"rule_id": "last", "action": "undo"})
        if asked == "지금 지킬 규칙":
            block = re.search(r"\[사용자가 정한 답하는 방식\]\n(.*?)\n\[/사용자가", " ".join(str(m["content"]) for m in body["messages"] if m["role"] == "system"), re.S)
            told = [str(m["content"]) for m in body["messages"][1:] if m["role"] == "system"]; ended = [x[2:] for text in told if "[이제 지키지 않는 규칙]" in text or "[고친 규칙]" in text for x in text.splitlines() if x.startswith("- ")]
            return done("지키는 규칙: " + (" / ".join(re.findall(r"(?m)^- rule_\w+ \([^)]*\): (.+)$", block[1])) if block else "없음") + "\n그만둔 규칙: " + (" / ".join(ended) or "없음"))
        # 개선 요청: 고쳐 줘|종류|제목|내용
        if asked.startswith("고쳐 줘|"):
            print(json.dumps({"heard": heard}, ensure_ascii=False), flush=True); _, kind, title, text = asked.split("|")
            if not heard: return call("improve_request", {"kind": kind, "title": title, "body": text})
            return done("개선 요청을 보냈습니다." if "개선 요청을 보냈습니다" in heard[-1] else f"보내지 못했습니다. {heard[-1][:80]}")
        # 웹에서 파일 받기: 받아줘 <주소> <링크 이름>
        if asked.startswith("받아줘 https://shop.example"):
            print(json.dumps({"heard": [t[:1200] for t in heard]}, ensure_ascii=False), flush=True); _, url, name = asked.split(" ", 2)
            if not heard: return call("browser_visit", {"url": url})
            if len(heard) == 1: return call("browser_act", {"site": "shop.example", "steps": [{"action": "click", **spot("button" if name.endswith("만들기") else "link", name)}]})
            if "still_loading" in heard[-1] and len(heard) < 5: return call("browser_look", {})
            return done("받은 파일을 붙였습니다." if "attached_files" in heard[-1] else "파일을 받지 못했습니다.")
        # 시험 가게를 열고 사용자에게 넘긴 뒤, 돌아온 화면에 있는 이름을 읽는다.
        shop = re.search(r"https://shop\.example\S*", asked)
        if shop:
            last = max(i for i, m in enumerate(body["messages"]) if m["role"] == "user")
            tools = [str(m["content"]) for m in body["messages"][last:] if m["role"] == "tool"]
            print(json.dumps({"tools": [t[:300] for t in tools]}, ensure_ascii=False), flush=True)
            if not tools: return call("browser_visit", {"url": shop[0]})
            if len(tools) == 1: return call("browser_ask_user", {"reason": "로그인 버튼까지 눌러 주세요"})
            out({"content": "로그인을 확인했습니다" if "환영합니다" in tools[-1] else "결제를 확인했습니다" if "결제 완료" in tools[-1] else "로그인하지 않았습니다"}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n"); return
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
            if not any(m["role"] == "tool" for m in body["messages"][last:]): return call("memory_forget", {"memory_id": forget[1], "content": forget[2].strip(), "keep": ""})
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
