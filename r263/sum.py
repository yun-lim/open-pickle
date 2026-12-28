import collections, glob
import xml.etree.ElementTree as E

ran, bad, why = collections.Counter(), collections.Counter(), collections.Counter()
for f in glob.glob("app/build/test-results/testDebugUnitTest/*.xml"):
    for c in E.parse(f).iter("testcase"):
        k = c.get("classname").split("x")[-1]
        ran[k] += 1
        for x in c.findall("failure"):
            bad[k] += 1
            why[(k, c.get("name")[:40], (x.get("message") or "")[:150].replace("\n", " "))] += 1
for k in ran:
    print("#### 합계", k, "돌린 시험", ran[k], "실패", bad[k])
for k, n in why.most_common(12):
    print("####   ", n, *k)
