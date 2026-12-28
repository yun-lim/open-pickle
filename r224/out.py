import glob,xml.etree.ElementTree as X
for p in sorted(glob.glob("android/app/build/test-results/testDebugUnitTest/*.xml")):
    r=X.parse(p).getroot(); print("##",r.get("name").split(".")[-1],r.get("tests"),"fail",r.get("failures"),"err",r.get("errors"))
    for c in r.iter("testcase"):
        f=c.find("failure")
        if f is not None: print("  FAILED",c.get("name"),(f.get("message") or "")[:400])
    for l in (r.findtext("system-out") or "").splitlines():
        if l.startswith("R224"): print(l[:1500])
