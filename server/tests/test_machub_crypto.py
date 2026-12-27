"""맥헙이 내보낸 시험 벡터로 정규형, 서명, 봉인을 확인한다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.machub import crypto, jcs

VECTORS = Path(__file__).parent / "vectors"


def load(name: str) -> dict[str, Any]:
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


JCS = load("jcs-v1.json")
SEALS = load("executor-seal-v1.json")
AUTH = load("device-auth-v1.json")
ENROLL = load("enroll-app-v3.json")
PINNED = SEALS["pinned_executor_key"]


def named(cases: list[dict[str, Any]]) -> Any:
    return pytest.mark.parametrize("case", cases, ids=[c["name"] for c in cases])


def sealed_by_pinned_key(payload: dict[str, Any], context: str) -> bool:
    return crypto.seal_is_valid(
        payload,
        context=context,
        executor_key_id=PINNED["key_id"],
        executor_public_key=PINNED["x963_b64u"],
    )


@named(JCS["valid"])
def test_canonical_form(case: dict[str, Any]) -> None:
    assert jcs.canonicalize(jcs.parse(case["input"])) == case["canonical"]


@named(JCS["invalid"])
def test_rejects_json_outside_the_profile(case: dict[str, Any]) -> None:
    with pytest.raises(jcs.JcsError) as error:
        jcs.canonicalize(jcs.parse(case["input"]))
    assert error.value.code == case["error"]


def test_very_deep_json_is_rejected_without_crashing() -> None:
    with pytest.raises(jcs.JcsError):
        jcs.parse("[" * 200_000)


@named(SEALS["cases"])
def test_seal_from_the_pinned_executor(case: dict[str, Any]) -> None:
    sealed = case["sealed"]
    assert sealed_by_pinned_key(sealed, case["context"])
    body = {k: v for k, v in sealed.items() if k != "executor_seal"}
    seal = sealed["executor_seal"]
    assert (
        crypto.seal_preimage(case["context"], seal["key_id"], seal["executor_time_ms"], body).hex()
        == case["seal"]["preimage_hex"]
    )


@named(SEALS["negative_cases"])
def test_altered_seals(case: dict[str, Any]) -> None:
    accepted = sealed_by_pinned_key(case["sealed"], case["verify_context"])
    assert accepted == (case["expected"] == "accept")


@named(AUTH["instruction_cases"])
def test_instruction_preimage(case: dict[str, Any]) -> None:
    preimage = crypto.instruction_preimage(**case["inputs"])
    assert preimage.hex() == case["expected"]["preimage_hex"]


def test_enrollment_preimage_and_proofs() -> None:
    enrollment, statement = ENROLL["app_enrollment"], ENROLL["statement"]
    canonical = jcs.canonicalize(statement)
    assert canonical == enrollment["statement_canonical"]
    preimage = crypto.enroll_preimage(canonical)
    assert preimage.hex() == ENROLL["expected"]["enroll_preimage_hex"]
    for name in ("device", "agent"):
        public = statement[f"{name}_key"]["public_key_x963_b64u"]
        assert crypto.verify(public, enrollment[f"{name}_sig"]["p1363_b64u"], preimage)
        assert not crypto.verify(public, enrollment[f"{name}_sig"]["p1363_b64u"], preimage + b"x")
        assert crypto.key_id("ck", crypto.b64u_decode(public)) == statement[f"{name}_key"]["key_id"]


def test_enrollment_result_seal() -> None:
    assert sealed_by_pinned_key(ENROLL["enroll_result_payload"], "node.enroll_result")


def test_private_key_round_trip_signs_verifiably() -> None:
    jwk = ENROLL["keys"]["agent_key"]["private_jwk_test_only"]
    key = crypto.load_private(jwk["d"])
    assert crypto.dump_private(key) == jwk["d"]
    assert crypto.public_b64u(key) == ENROLL["statement"]["agent_key"]["public_key_x963_b64u"]
    assert crypto.verify(crypto.public_b64u(key), crypto.sign(key, b"hello"), b"hello")


@pytest.mark.parametrize("text", ["QQ==", "QR", "A", "Q+", "Q\n", "가나다라", "QUI "])
def test_non_canonical_base64url_is_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        crypto.b64u_decode(text)
