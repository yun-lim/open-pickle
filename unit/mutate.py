"""고침을 하나씩 되돌려 시험이 빨개지는지 본다. 인자는 되돌릴 것의 이름."""
import pathlib, sys
ui = pathlib.Path('android/app/src/main/java/com/openpickle/app/ui')
def sub(p, a, b):
    s = p.read_text(); assert s.count(a) == 1, (p.name, a, s.count(a)); p.write_text(s.replace(a, b))
page, what = ui / 'BrowserHandover.kt', sys.argv[1]
if what == 'stacked': sub(page, 'orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= WIDE_MIN_DP', 'orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= 9 * WIDE_MIN_DP')
if what == 'split': sub(page, ' && screenWidthDp >= WIDE_MIN_DP', '')
if what == 'pushed':  # 입력 칸과 끝내기도 함께 밀리게 둔다
    sub(page, '''                            if (secure) PageButtons(session, typing, wide = true)
                        }
                        Controls(site, session, secure, typing)''', '''                            if (secure) PageButtons(session, typing, wide = true)
                            Controls(site, session, secure, typing)
                        }''')
