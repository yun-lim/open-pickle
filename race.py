import pathlib, subprocess, re
T = pathlib.Path("tests/test_stop.py"); J = pathlib.Path("app/jobs.py"); test, jobs = T.read_text(), J.read_text()
old = jobs.replace("job.stopping = job.busy.locked()", "job.stopping = True"); assert old != jobs
def run(name, *args):
    r = subprocess.run(["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], capture_output=True, text=True)
    last = [l for l in r.stdout.splitlines() if re.search(r"^FAILED|\d+ (passed|failed)", l)]
    print("RACE", name, "| 멈춘 채 남음", r.stdout.count("STUCK "), "끝남", r.stdout.count("ENDED "), "|", " / ".join(last)[:300], flush=True)
NEW = "approved_while_the_stop"; FLAKY = "did_not_begin_before_the_stop"
stuck = lambda n: run(n, "-s", "tests/test_stuck.py")
pathlib.Path("tests/test_stuck.py").write_text(pathlib.Path("../stuck.py").read_text())
J.write_text(old); stuck("고치기 전 겹치기")
J.write_text(jobs); stuck("고친 뒤 겹치기")
