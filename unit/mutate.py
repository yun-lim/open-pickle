"""고침을 하나씩 되돌려 시험이 빨개지는지 본다. 인자는 되돌릴 것의 이름."""
import pathlib, sys
ui = pathlib.Path('android/app/src/main/java/com/openpickle/app/ui')
def sub(p, a, b):
    s = p.read_text(); assert s.count(a) == 1, (p.name, a, s.count(a)); p.write_text(s.replace(a, b))
page, what = ui / 'BrowserHandover.kt', sys.argv[1]
if what == 'stacked': sub(page, 'orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= WIDE_MIN_DP', 'orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= 9 * WIDE_MIN_DP')
if what == 'split': sub(page, ' && screenWidthDp >= WIDE_MIN_DP', '')
if what == 'hidden': sub(page, 'if (typing) SiteLine(site, session)', '')
if what == 'large-only':  # 앞의 고침(bfb73cdc): 글자가 클 때만 주소를 옮긴다
    sub(page, 'if (typing) SiteLine(site, session)', 'if (typing && density.fontScale >= 1.5f) SiteLine(site, session)')
    sub(page, 'if (!typing) {\n                                header()', 'if (!typing || density.fontScale < 1.5f) {\n                                header()')
if what == 'two-lines': sub(page, 'labelLines = if (typing) 1 else Int.MAX_VALUE', 'labelLines = Int.MAX_VALUE')
if what == 'pushed':  # 입력 칸과 끝내기도 함께 밀리게 둔다
    sub(page, '''                            }
                        }
                        Controls(site, session, secure, typing)''', '''                            }
                            Controls(site, session, secure, typing)
                        }''')
if what == 'tablet': sub(page, 'val roomy = !typing || maxHeight >= PAGE_BUTTONS_ROOM', 'val roomy = !typing')
