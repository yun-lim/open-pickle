"""deploy/aws/setup.sh 를 받은 명령을 적기만 하는 가짜 aws 로 돌린다."""

from __future__ import annotations

import os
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
  "iam create-access-key"*) printf '{KEY_ID}\\t{SECRET}\\n' ;;
  "sagemaker create-endpoint "*) touch endpoint ;;
  "sagemaker delete-endpoint "*) rm endpoint ;;
  "sagemaker list-endpoints"*) [ ! -e endpoint ] || echo Creating ;;
  "sagemaker wait endpoint-in-service"*) exit "$STARTS" ;;
esac
"""


@pytest.fixture
def setup(tmp_path):
    shutil.copy(SCRIPT, tmp_path / "setup.sh")
    aws = tmp_path / "bin/aws"
    aws.parent.mkdir()
    aws.write_text(FAKE_AWS)
    aws.chmod(0o755)

    def run(*options: str, quota: str = "1.0", starts: int = 0):
        env = {"PATH": f"{aws.parent}:{os.environ['PATH']}", "QUOTA": quota, "STARTS": str(starts)}
        done = subprocess.run(
            ["bash", tmp_path / "setup.sh", *options], env=env, capture_output=True, text=True
        )
        calls = tmp_path / "calls"
        return done, calls.read_text().splitlines() if calls.exists() else []

    return run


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
    done, calls = setup("--apply", "--email", "me@example.com", quota="0.0")
    assert done.returncode == 1 and "request-service-quota-increase" in done.stdout
    assert [call.split()[0] for call in calls] == ["service-quotas"]


def test_the_server_reads_what_the_script_writes(setup, tmp_path):
    done, calls = setup("--apply", "--email", "me@example.com", "--keep-warm", "12")
    assert done.returncode == 0, done.stderr
    written = tmp_path / ".env"
    assert written.stat().st_mode & 0o777 == 0o600
    settings = Settings(_env_file=written)
    assert settings.can_make_images and settings.image_keep_warm_minutes == 12
    assert settings.image_bucket == "open-pickle-media-123456789012"
    assert settings.aws_secret_access_key.get_secret_value() == SECRET
    assert SECRET not in done.stdout + done.stderr + "\n".join(calls)
    alarm = next(call for call in calls if "--alarm-name open-pickle-image-off" in call)
    assert "--evaluation-periods 12 --treat-missing-data breaching" in alarm


def test_a_server_that_does_not_start_is_deleted(setup, tmp_path):
    done, calls = setup("--apply", "--email", "me@example.com", starts=255)
    assert done.returncode == 1 and "지웠습니다" in done.stderr
    assert not (tmp_path / "endpoint").exists()
    assert not any(call.startswith("iam create-access-key") for call in calls)
