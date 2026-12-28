import sys
M = "android/app/src/main/java/com/openpickle/app/ui/BrowserHandover.kt"
t = open(M).read()


def swap(a, b):
    global t
    assert t.count(a) == 1, (t.count(a), a)
    t = t.replace(a, b)


for how in sys.argv[1:]:
    if how == "shot":
        swap("window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)", "window?.hashCode()")
    if how == "fix":
        swap("val tight = wide && typing && density.fontScale >= LARGE_TEXT", "val tight = wide && typing")
    if how == "m-below":
        swap("orientation == Configuration.ORIENTATION_LANDSCAPE && screenWidthDp >= WIDE_MIN_DP", "screenWidthDp < 0")
    if how == "m-width":
        swap(" && screenWidthDp >= WIDE_MIN_DP", "")
    if how == "m-tight":
        swap("val tight = wide && typing && density.fontScale >= LARGE_TEXT", "val tight = false")
    if how == "m-line":
        swap("if (typing) SiteLine(site, session)", "")
    if how == "m-scroll":
        swap("""                            }
                        }
                        Controls(site, session, secure, typing)
""", """                            }
                            Controls(site, session, secure, typing)
                        }
""")
open(M, "w").write(t)
