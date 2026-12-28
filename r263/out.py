import glob
import xml.etree.ElementTree as E

for f in sorted(glob.glob("app/build/test-results/testDebugUnitTest/*.xml")):
    t = E.parse(f)
    r = t.getroot()
    print("#### SUITE", r.get("name").split(".")[-1], "tests", r.get("tests"), "failures", r.get("failures"), "errors", r.get("errors"))
    for o in t.iter("system-out"):
        for l in (o.text or "").splitlines():
            if l.startswith("####"):
                print(l)
    for c in t.iter("testcase"):
        for x in c.findall("failure"):
            print("#### FAIL", c.get("name"), "|", (x.get("message") or "")[:260].replace("\n", " "))
