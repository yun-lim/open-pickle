"""deploy/aws/setup.sh 를 받은 명령을 적기만 하는 가짜 aws 로 돌린다."""

from __future__ import annotations

import json
import os
import pty
import shutil
import subprocess
from pathlib import Path

import pytest

from app.config import Settings

SCRIPT = Path(__file__).parents[2] / "deploy/aws/setup.sh"
KEY_ID, SECRET = "AKIDTESTONLY", "aws-secret-for-tests"
FAKE_AWS = f"""#!/usr/bin/env bash
echo "$*" >> calls
case "$*" in
  "sts get-caller-identity"*) echo 123456789012 ;;
  "service-quotas list-service-quotas"*) printf 'L-1\\t%s\\n' "$QUOTA" ;;
  "iam list-access-keys"*) [ ! -e key ] || echo {KEY_ID} ;;
  "iam create-access-key"*) touch key; printf '{KEY_ID}\\t{SECRET}\\n' ;;
  "sagemaker create-endpoint "*) printf '%b' "$STATES" > endpoint; echo "${{!#}}" > config ;;
  "sagemaker delete-endpoint "*) rm endpoint ;;
  # 볼 때마다 다음 상태가 되고 마지막 상태에 머문다.
  "sagemaker list-endpoints"*)
    [ ! -e endpoint ] || {{ head -n 1 endpoint; [ "$(wc -l < endpoint)" -lt 2 ] || sed -i 1d endpoint; }} ;;
  "sagemaker describe-endpoint"*EndpointConfigName*) cat config ;;
  "sagemaker describe-endpoint"*FailureReason*) echo "no capacity" ;;
  "bedrock get-foundation-model-availability"*) cat agreement 2>/dev/null || echo NOT_AVAILABLE ;;
  "bedrock list-foundation-model-agreement-offers"*) echo offer-1 ;;
  "bedrock create-foundation-model-agreement"*) [ -n "$AGREED" ] || exit 1; echo "$AGREED" > agreement ;;
esac
"""
EMAIL = ("--email", "me@example.com")


@pytest.fixture
def setup(tmp_path):
    shutil.copy(SCRIPT, tmp_path / "setup.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"aws": FAKE_AWS, "sleep": "#!/bin/sh\nexec /bin/sleep 0.05\n"}.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()

    def run(
        *options: str,
        quota="1.0",
        states="Creating\nInService\n",
        hang_up_at="",
        agreed="AVAILABLE",
    ):
        command = ["bash", str(tmp_path / "setup.sh"), *options]
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "QUOTA": quota,
            "STATES": states,
            "AGREED": agreed,
        }
        if hang_up_at:
            return _run_and_close_the_window(command, env, hang_up_at), calls.read_text().splitlines()
        done = subprocess.run(command, env=env, capture_output=True, text=True)
        return done, calls.read_text().splitlines()

    return run


def _run_and_close_the_window(command: list[str], env: dict[str, str], at: str) -> int:
    """터미널에서 돌리다가 그 글이 나오면 창을 닫고, 스크립트가 끝난 값을 돌려준다."""
    child, window = pty.fork()
    if child == 0:
        os.execvpe(command[0], command, env)
    seen = b""
    while at.encode() not in seen:
        seen += os.read(window, 1024)
    os.close(window)
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


@pytest.mark.parametrize("options", [(), ("--delete",), ("--new-key", "--model", "some/model")])
def test_nothing_changes_without_apply(setup, tmp_path, options):
    done, calls = setup(*options)
    assert done.returncode == 0 and "아직 아무것도 바꾸지 않았습니다" in done.stdout
    assert all(call.startswith("service-quotas list-") for call in calls)
    assert not (tmp_path / ".env").exists()


def test_the_plan_tells_what_it_makes_and_costs(setup):
    text = setup("--keep-warm", "10")[0].stdout
    for part in ("ml.g6.xlarge", "black-forest-labs/FLUX.2-klein-4B", "$1.1267", "약 $0.38", "10분 뒤 0대"):
        assert part in text


def test_an_account_without_a_gpu_makes_nothing(setup):
    done, calls = setup("--apply", *EMAIL, quota="0.0")
    assert done.returncode == 1 and "request-service-quota-increase" in done.stdout
    assert [call.split()[0] for call in calls] == ["service-quotas"]


def test_the_server_reads_what_the_script_writes(setup, tmp_path):
    done, calls = setup("--apply", *EMAIL, "--keep-warm", "12")
    assert done.returncode == 0, done.stderr
    assert "켜는 중, 0분 지남" in done.stdout
    written = tmp_path / ".env"
    assert written.stat().st_mode & 0o777 == 0o600
    settings = Settings(_env_file=written)
    assert settings.can_make_images and settings.image_keep_warm_minutes == 12
    assert settings.image_bucket == "open-pickle-media-123456789012"
    assert settings.aws_secret_access_key.get_secret_value() == SECRET
    assert SECRET not in done.stdout + done.stderr + "\n".join(calls)
    alarm = next(call for call in calls if "--alarm-name open-pickle-image-off" in call)
    assert "--evaluation-periods 12 --treat-missing-data breaching" in alarm


def _agreed(calls: list[str]) -> list[str]:
    return [call for call in calls if call.startswith("bedrock create-foundation-model-agreement")]


def test_the_terms_of_the_video_model_are_shown_and_agreed_once(setup, tmp_path):
    shown = setup("--video")[0].stdout
    for part in ("사용 약관에 동의한다", "bedrock/third-party-models", "5초 540p 하나가 $3.75"):
        assert part in shown
    setup("--apply", *EMAIL, "--video")
    done, calls = setup("--apply", *EMAIL, "--video")
    assert done.returncode == 0
    (call,) = _agreed(calls)
    assert call.endswith("--model-id luma.ray-v2:0 --offer-token offer-1")
    # 서버는 이 모델 하나만 부르고 이 버킷에만 적는다.
    written = "\n".join(calls).partition("--policy-name media --policy-document ")[2]
    rules = json.JSONDecoder().raw_decode(written)[0]["Statement"]
    assert [rule for rule in rules if "bedrock:" in str(rule) or "/video/" in str(rule)] == [
        {
            "Effect": "Allow",
            "Action": "bedrock:InvokeModel",
            "Resource": [
                "arn:aws:bedrock:us-west-2::foundation-model/luma.ray-v2:0",
                "arn:aws:bedrock:us-west-2:123456789012:async-invoke/*",
            ],
        },
        {
            "Effect": "Allow",
            "Action": "bedrock:GetAsyncInvoke",
            "Resource": "arn:aws:bedrock:us-west-2:123456789012:async-invoke/*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:PutObject", "s3:GetObject"],
            "Resource": "arn:aws:s3:::open-pickle-media-123456789012/video/*",
        },
    ]
    assert Settings(_env_file=tmp_path / ".env").can_make_videos


@pytest.mark.parametrize("again", [(), ("--new-key",), ("--budget", "30")])
def test_videos_are_set_up_only_when_asked(setup, tmp_path, again):
    setup("--apply", *EMAIL)
    done, calls = setup("--apply", *EMAIL, *again)
    assert done.returncode == 0, done.stderr
    assert "약관에 동의한다" not in done.stdout and "쓰려면 --video" in done.stdout
    assert not any("bedrock" in call for call in calls)
    settings = Settings(_env_file=tmp_path / ".env")
    assert settings.can_make_images and not settings.can_make_videos


@pytest.mark.parametrize(
    ("agreed", "reason"), [("", "약관에 동의하지 못했습니다"), ("PENDING", "아직 열리지 않았습니다")]
)
def test_a_video_model_that_does_not_open_stops_before_the_gpu(setup, agreed, reason):
    done, calls = setup("--apply", *EMAIL, "--video", agreed=agreed)
    assert done.returncode == 1 and reason in done.stderr and "--video 를 빼세요" in done.stderr
    assert _made(calls) == 0


def test_the_key_can_be_sealed_for_the_server(setup, tmp_path):
    key, certificate, sealed = (tmp_path / name for name in ("seal.key", "seal.pem", "sealed.pem"))
    make = "req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=open-pickle"
    subprocess.run(
        ["openssl", *make.split(), "-keyout", key, "-out", certificate], check=True, capture_output=True
    )
    done, _ = setup("--apply", *EMAIL, "--seal", str(certificate))
    assert done.returncode == 0, done.stderr
    assert SECRET not in done.stdout + done.stderr and not (tmp_path / ".env").exists()

    begin, end = "-----BEGIN CMS-----", "-----END CMS-----"
    sealed.write_text(begin + done.stdout.split(begin)[1].split(end)[0] + end + "\n")
    opened = subprocess.run(
        ["openssl", "cms", "-decrypt", "-inform", "PEM", "-inkey", key, "-in", sealed],
        check=True,
        capture_output=True,
    )
    (tmp_path / "opened").write_bytes(opened.stdout)
    settings = Settings(_env_file=tmp_path / "opened")
    assert settings.can_make_images
    assert settings.aws_secret_access_key.get_secret_value() == SECRET


def test_a_file_that_cannot_seal_makes_nothing(setup, tmp_path):
    (tmp_path / "seal.pem").write_text("ssh-ed25519 AAAA")
    done, calls = setup("--apply", *EMAIL, "--seal", str(tmp_path / "seal.pem"))
    assert done.returncode == 1 and calls == []


def _made(calls: list[str]) -> int:
    return sum(call.startswith("sagemaker create-endpoint ") for call in calls)


@pytest.mark.parametrize("left", ["Creating\nInService\n", "InService\n", "Updating\nInService\n"])
def test_running_again_keeps_the_server_that_was_left(setup, tmp_path, left):
    setup("--apply", *EMAIL)
    (tmp_path / "endpoint").write_text(left)
    done, calls = setup("--apply", *EMAIL)
    assert done.returncode == 0 and "전에 만든 것을 그대로 씁니다" in done.stdout
    assert _made(calls) == 1 and not any("delete-endpoint " in call for call in calls)
    assert sum("--alarm-name open-pickle-image-off" in call for call in calls) == 2


@pytest.mark.parametrize("left", ["Deleting\nDeleting\n\n", "Failed\n"])
def test_running_again_replaces_a_server_that_is_gone(setup, tmp_path, left):
    setup("--apply", *EMAIL)
    (tmp_path / "endpoint").write_text(left)
    done, calls = setup("--apply", *EMAIL)
    assert done.returncode == 0 and _made(calls) == 2


def test_a_server_that_does_not_start_is_deleted(setup, tmp_path):
    done, calls = setup("--apply", *EMAIL, states="Creating\nFailed\n")
    assert done.returncode == 1 and "no capacity" in done.stderr and "지웠습니다" in done.stderr
    assert not (tmp_path / "endpoint").exists()
    assert not any(call.startswith("iam create-access-key") for call in calls)


def test_closing_the_window_does_not_leave_the_server_on(setup, tmp_path):
    ended, calls = setup("--apply", *EMAIL, states="Creating\n", hang_up_at="켜는 중")
    assert ended != 0 and _made(calls) == 1
    assert not (tmp_path / "endpoint").exists()
