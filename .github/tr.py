import glob, os, sys, xml.etree.ElementTree as E
base = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.capy/work/wt-media/android/app/build/test-results/testDebugUnitTest")
for p in sorted(glob.glob(base + "/*.xml")):
    r = E.parse(p).getroot()
    print(r.get("name").split(".")[-1], r.get("tests"), "fail", r.get("failures"), "err", r.get("errors"), "skip", r.get("skipped"), r.get("time"))
    for c in r.iter("testcase"):
        for f in c.findall("failure") + c.findall("error"):
            print("  FAILED", c.get("name"), "\n     ", (f.text or "")[:1200].replace("\n", "\n      "))
