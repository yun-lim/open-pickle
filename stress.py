"""지금 main 의 서버 시험을 바쁜 기계에서 되풀이해, 가끔 실패하는 것을 찾는다."""
import multiprocessing, pathlib, re, subprocess, sys, time
kind, rounds = sys.argv[1], int(sys.argv[2])
SUSPECTS = ["tests/test_browser_login.py::test_a_form_without_an_answer_may_have_been_taken", "tests/test_browser_login.py::test_a_payment_window_goes_back_by_itself",
  "tests/test_browser_login.py::test_a_window_opened_by_the_window_of_an_ad", "tests/test_browser_handover.py::test_an_address_picked_in_another_window_is_not_listed",
  "tests/test_calculator.py::test_heavy_expressions_end_quickly", "tests/test_model_line.py::test_work_that_hangs_ends_at_its_own_limit_even_if_chats_keep_cutting_it",
  "tests/test_stop.py::test_a_word_being_heard_when_the_stop_comes_is_answered_on_its_own", "tests/test_turns.py::test_a_card_seen_before_its_reading_is_recorded_counts_as_outside",
  "tests/test_resume.py::test_a_real_restart_answers_and_tells_the_reconnected_app", "tests/test_postgres.py::test_state_survives_restart", "tests/test_wrap_up.py::test_making_many_files_adds_time_only_once"]
def burn():
    while True: sum(i * i for i in range(10000))
if kind == "suspects":
    for _ in range(3): multiprocessing.Process(target=burn, daemon=True).start()
pathlib.Path("../out").mkdir(exist_ok=True)
for n in range(rounds):
    args = ["-n", "8", "--dist", "worksteal"] + (["--count", "25", *SUSPECTS] if kind == "suspects" else [])
    at = time.time()
    r = subprocess.run(["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", *args], capture_output=True, text=True, errors="replace")
    pathlib.Path(f"../out/{kind}-{n}.log").write_text(r.stdout + r.stderr)
    last = [l for l in r.stdout.splitlines() if re.search(r"\d+ (passed|failed)", l)][-1:]
    print("FLAKY", kind, n, f"{time.time() - at:.0f}s", *last, flush=True)
    for l in r.stdout.splitlines():
        if re.match(r"(FAILED|ERROR) ", l): print("FLAKY  ", l[:260], flush=True)
