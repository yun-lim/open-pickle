"""검토용: 견본 파일을 만들고 시간을 잰다. server 폴더에서 돌린다."""
import asyncio, io, pathlib, resource, sys, time
sys.path.insert(0, ".")
from app.documents import make_file
async def pdf(page): return page.encode()
def maker(kind):
    async def make(text, name): return (await make_file("f", f"{name}.{kind}", text, pdf)).data
    return make
out = pathlib.Path("/tmp/made"); out.mkdir(exist_ok=True)
F = {"docx": maker("docx"), "pptx": maker("pptx")}
T = {**F, "pdf": maker("pdf")}
cell = "\n".join
samples = {
 "normal": "# 사업 계획\n요약 글\n\n## 일정\n1. 첫째\n2. 둘째\n   - 안의 것 **굵게** `코드`\n3. 셋째\n\n| 날짜 | 금액 |\n|---|--:|\n| 1월 5일 | 3,000 |\n\n> 인용\n\n```\na\n  b\n```\n\n- [x] 했음\n- [ ] 아직\n\n[링크](https://a.example/?a=1&b=2)\n\n메모: 말할 것",
 "zero": "## 순서\n0. 준비\n1. 시작\n2. 끝",
 "bigstart": "## 순서\n가\n\n100000. 십만 번째\n100001. 다음",
 "dates": "## 일정\n2027. 1. 5. 계약 시작\n2027. 1. 9. 계약 끝\n2027. 2. 1. 잔금",
 "skipped": "## 번호\n1. 첫째\n3. 셋째\n7. 일곱째",
 "tail": "## 설치\n1. 설치한다\n   ```\n   pip install x\n   ```\n   끝나면 100번 포트를 연다\n2. 켠다",
 "cols40": "| " + " | ".join(f"c{n}" for n in range(40)) + " |\n|" + "---|" * 40 + "\n| " + " | ".join(str(1000 + n) for n in range(40)) + " |",
 "cols64": "| " + " | ".join(f"c{n}" for n in range(64)) + " |\n|" + "---|" * 64 + "\n| " + " | ".join(str(1000 + n) for n in range(64)) + " |",
 "longcell": "| 이름 | 설명 |\n|---|---|\n| 긴 칸 | " + " ".join(f"M{n:04} 이 문장은 칸 안에 길게 이어지는 설명입니다." for n in range(400)) + " |\n| 다음 | END9999 |",
 "emoji": "# 👨‍👩‍👧 가족\n\n글 😀 \u200b끝 \U00020000 𝒳 \u202e뒤집힘\u202c",
 "deep": "\n".join("  " * n + f"- 깊이 {n}" for n in range(9)),
 "links": "[가](//evil.example/share/x) [나](smb://evil/x) [다](search-ms:query=x) [라](보고서.docx) [마](https://a.example/%zz) [바](https://한글.example/길?q=가나) [사](http://[::1)",
 "manytables": "\n\n".join("| a | b |\n|---|---|\n| 1 | 2 |" for _ in range(20)),
 "mixed": "## 섞임\n1. 하나\n3. 셋\n7. 일곱\n8. 여덟\n8. 또\n9. 아홉\n\n1) 가\n2) 나\n\n01. 영\n\n40000. 큰\n40001. 다음",
 "checks": "## 할 일\n1. [x] 계약\n2. [ ] 입금\n- [x] 했음",
 "wide": "| 견적 |\n| 우유 | 2 | 3,000 | 비고 |\n| 빵 | 1",
 "nested": "## 단계\n1. 하나\n2. 둘\n  - 아래\n    - 더 아래\n3. 셋\n  1. 셋의 하나\n  2. 셋의 둘\n10. 열",
 "titleonly": "# 표지\n\n## 할 일\n- 가\n\n## 감사합니다\n\n메모: 인사",
 "cols63": "| " + " | ".join(f"c{n}" for n in range(63)) + " |\n|" + "---|" * 63 + "\n| " + " | ".join(str(1000 + n) for n in range(63)) + " |",
 "slides200": "\n".join(f"## {n}\n메모: {n}" for n in range(200)),
}
for name, text in samples.items():
    for kind, make in F.items():
        try: (out / f"{name}.{kind}").write_bytes(asyncio.run(make(text, name))); print("RES 만듦", name, kind)
        except Exception as e: print("RES 만들지 못함", name, kind, type(e).__name__, str(e)[:140])
N = 100_000
slow = {
 "한 글자 목록": "- a\n" * (N // 4), "번호 목록": "1. a\n" * (N // 5), "굵은 글씨": "**a** b " * (N // 8), "한 글자 문단": "a\n\n" * (N // 3),
 "두 칸 표": "| a | b |\n|---|---|\n" + "| 1 | 2 |\n" * (N // 10), "칸 많은 표": "|" + "a|" * 16000 + "\n|" + "-|" * 16000 + "\n|" + "b|" * 16000,
 "긴 낱말": "a" * N, "낱말": "가나 " * (N // 3), "다른 링크": "".join(f"[a](x{n}) " for n in range(N // 12)), "닫지 않은 굵기": "**a " * (N // 4),
 "넓은 표": ("|" + " 가 |" * 60 + "\n") * 300, "번호 뒤섞임": "".join(f"{n * 7 % 900 + 2}. 가\n" for n in range(400)), "작은 목록 500개": "".join(f"제목 {k}\n\n1. 가\n2. 나\n\n" for k in range(500)), "메모 많은 장": "".join(f"## {n}\n메모: 말 {n}\n\n글 {n}\n\n" for n in range(199)), "표 여럿": "| a | b |\n|---|---|\n| 1 | 2 |\n\n" * (N // 40),
 "코드 섞임": "**`a`" * (N // 5), "인용": "> " * 20 + "a\n" + "> a\n" * (N // 5), "제목": "### a\n" * (N // 6), "코드": "```\n" + "a\n" * (N // 2) + "```", "막대": "|" * N, "막대와 빈칸": "| " * (N // 2) + "x",
 "여는 괄호": "[" * N, "별": "*" * N, "별과 글자": "*a" * (N // 2), "밑줄": "_a " * (N // 3), "역따옴표": "`" * N, "주소": "http://a.example/" + "a" * N, "&": "&" * N, "메모": "메모:\n" * (N // 4),
}
async def timed(name, kind, make, text):
    worst, done = 0.0, False
    async def ticks():
        nonlocal worst
        while not done:
            t = time.perf_counter(); await asyncio.sleep(0.01); worst = max(worst, time.perf_counter() - t - 0.01)
    tick = asyncio.create_task(ticks()); await asyncio.sleep(0.05); start = time.perf_counter()
    try: size = len(await make(text[:N], "t")); said = f"{size // 1024}KB"
    except BaseException as e: said = f"{type(e).__name__} {str(e)[:60]}"
    took = time.perf_counter() - start; done = True; await tick
    print(f"RES 시간 {name} {kind}: {took:.1f}초, 다른 일이 멈춘 가장 긴 시간 {worst * 1000:.0f}ms, {said}, 메모리 최대 {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}MB", flush=True)
async def main():
    for name, text in slow.items():
        for kind, make in T.items(): await timed(name, kind, make, text)
    heavy = slow["한 글자 목록"]
    start = time.perf_counter(); await asyncio.gather(*(timed(f"셋을 함께({n})", "docx", F["docx"], heavy) for n in range(3)))
asyncio.run(main())
