"""그림과 영상을 만들 때 쓰는 AWS 요청. S3, SageMaker, Bedrock 의 몇 가지뿐이라 SDK 대신 서명만 한다.

열쇠와 AWS 의 응답 본문은 오류와 로그에 넣지 않는다. 서명 오류의 본문에는 열쇠 id 가 들어 있다.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import SecretStr

from .events import utcnow

# deploy/aws/setup.sh 가 모든 것을 만드는 곳
REGION = "us-west-2"
TIMEOUT_SECONDS = 30.0
# 그림 하나는 몇 MB 다. 잘못 놓인 큰 파일로 서버의 메모리를 채우지 않는다.
MAX_RESPONSE_BYTES = 30_000_000
# 영상은 받지 못하면 이미 낸 몇 달러를 버리므로, 9초에 나올 만한 크기보다 넉넉하게 받는다.
MAX_VIDEO_BYTES = 60_000_000
NO_SERVER = "AWS 에 그림 서버나 저장소가 없습니다. deploy/aws 의 준비 스크립트를 확인해야 합니다"
NO_ORDER = "AWS 에서 이 영상을 찾지 못했습니다"
BAD_VIDEO = "영상 모델이 부탁을 받지 않았습니다. 설명이 너무 길거나 사진의 가로나 세로가 512px 보다 작을 수 있습니다"
_ERROR_CODE = re.compile(r"<Code>(\w+)</Code>")


class AwsError(Exception):
    """AWS 가 요청을 받지 않았거나 답이 없다. 메시지는 사용자에게 그대로 보여도 된다."""


class AwsUnreachable(AwsError):
    """연결이 끊겼거나 AWS 가 잠시 답하지 못한다. 다시 하면 될 수 있고, 보낸 요청은 받았을 수도 있다."""


class AwsBusy(AwsUnreachable):
    """한도에 걸려 AWS 가 요청을 받지 않았다. 다시 하면 될 수 있다."""


def signed_headers(
    method: str,
    url: httpx.URL,
    service: str,
    region: str,
    key_id: str,
    secret: str,
    headers: Mapping[str, str],
    body: bytes,
    now: datetime,
) -> dict[str, str]:
    """AWS Signature Version 4. 주소에 물음표 뒤가 없는 요청만 서명한다."""
    path = url.raw_path.decode()
    if service != "s3":
        # S3 가 아니면 이미 바꿔 적은 주소(%3A)를 한 번 더 바꿔(%253A) 서명한다.
        path = quote(path, safe="/-_.~")
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256(body).hexdigest()
    signed = {name.lower(): value.strip() for name, value in headers.items()}
    signed |= {"host": url.host, "x-amz-content-sha256": digest, "x-amz-date": stamp}
    names = ";".join(sorted(signed))
    lines = [f"{name}:{signed[name]}" for name in sorted(signed)]
    request = "\n".join([method, path, "", *lines, "", names, digest])
    scope = f"{stamp[:8]}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(request.encode()).hexdigest()]
    )
    key = f"AWS4{secret}".encode()
    for part in scope.split("/"):
        key = hmac.digest(key, part.encode(), "sha256")
    signature = hmac.new(key, to_sign.encode(), "sha256").hexdigest()
    return signed | {
        "authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, "
        f"SignedHeaders={names}, Signature={signature}"
    }


def _error_code(response: httpx.Response) -> str:
    try:
        code = str(response.json().get("__type") or response.json().get("Code") or "")
    except (ValueError, AttributeError):
        found = _ERROR_CODE.search(response.text[:2000])
        code = found[1] if found else ""
    code = response.headers.get("x-amzn-errortype", code).partition(":")[0].rpartition("#")[2]
    return code if code.isalnum() else ""


def _refused(response: httpx.Response, invalid: str = NO_SERVER) -> AwsError:
    """invalid 는 요청의 내용이 틀렸다고 할 때 보일 이유다."""
    status, code = response.status_code, _error_code(response)
    if status == 429 or status >= 500 or "Throttl" in code or "QuotaExceeded" in code:
        busy = status < 500 or "Throttl" in code
        why = f"AWS 가 잠시 답하지 못했습니다 ({status} {code})".replace(" )", ")")
        return AwsBusy(why) if busy else AwsUnreachable(why)
    if status in (401, 403):
        why = "AWS 열쇠가 맞지 않거나 권한이 없습니다. 서버의 AWS 설정을 확인해야 합니다"
    elif "ValidationException" in code or "ValidationError" in code or status == 404:
        why = invalid
    else:
        why = "AWS 가 요청을 받지 않았습니다"
    return AwsError(f"{why} ({status} {code})".replace(" )", ")"))


class Aws:
    def __init__(
        self,
        key_id: SecretStr,
        secret: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._key_id = key_id
        self._secret = secret
        self._transport = transport

    async def _send(
        self,
        method: str,
        service: str,
        host: str,
        path: str,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        seconds: float = TIMEOUT_SECONDS,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> httpx.Response:
        url = httpx.URL(f"https://{host}{path}")
        signed = signed_headers(
            method,
            url,
            service,
            REGION,
            self._key_id.get_secret_value(),
            self._secret.get_secret_value(),
            headers or {},
            body,
            utcnow(),
        )
        try:
            async with (
                asyncio.timeout(seconds),
                httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT_SECONDS) as client,
                client.stream(method, url, headers=signed, content=body) as response,
            ):
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise AwsError("AWS 가 보낸 결과가 너무 커서 받지 않았습니다")
                # 이미 풀어서 읽었으므로 압축했다는 표시는 뺀다.
                kept = httpx.Headers(response.headers)
                kept.pop("content-encoding", None)
                return httpx.Response(response.status_code, headers=kept, content=bytes(data))
        except (httpx.HTTPError, TimeoutError):
            raise AwsUnreachable("AWS 에 연결하지 못했습니다") from None

    # --- S3 ---

    async def _object(
        self, method: str, bucket: str, key: str, body: bytes = b"", **limits: Any
    ) -> httpx.Response:
        host = f"{bucket}.s3.{REGION}.amazonaws.com"
        return await self._send(method, "s3", host, f"/{key}", body=body, **limits)

    async def put(self, bucket: str, key: str, body: bytes) -> None:
        response = await self._object("PUT", bucket, key, body)
        if response.status_code != 200:
            raise _refused(response)

    async def get(self, bucket: str, key: str, **limits: Any) -> bytes | None:
        """아직 없으면 None. limits 는 _send 의 seconds 와 max_bytes 이다."""
        response = await self._object("GET", bucket, key, **limits)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise _refused(response)
        return response.content

    async def delete(self, bucket: str, key: str) -> None:
        response = await self._object("DELETE", bucket, key)
        if response.status_code not in (200, 204, 404):
            raise _refused(response)

    # --- SageMaker ---

    async def endpoint(self, name: str) -> dict[str, Any]:
        response = await self._send(
            "POST",
            "sagemaker",
            f"api.sagemaker.{REGION}.amazonaws.com",
            "/",
            {
                "content-type": "application/x-amz-json-1.1",
                "x-amz-target": "SageMaker.DescribeEndpoint",
            },
            json.dumps({"EndpointName": name}).encode(),
        )
        if response.status_code != 200:
            raise _refused(response)
        return response.json()

    async def invoke_later(
        self, endpoint: str, input_uri: str, attributes: str, *, wait: int, run: int
    ) -> tuple[str, str]:
        """요청을 줄 세우고, 결과와 실패 이유가 놓일 S3 주소를 돌려준다.

        wait 초 안에 시작하지 못하거나 run 초 안에 끝나지 않으면 AWS 가 버린다.
        """
        response = await self._send(
            "POST",
            "sagemaker",
            f"runtime.sagemaker.{REGION}.amazonaws.com",
            f"/endpoints/{endpoint}/async-invocations",
            {
                "x-amzn-sagemaker-content-type": "application/json",
                "x-amzn-sagemaker-accept": "application/json",
                "x-amzn-sagemaker-custom-attributes": attributes,
                "x-amzn-sagemaker-inputlocation": input_uri,
                "x-amzn-sagemaker-requestttlseconds": str(wait),
                "x-amzn-sagemaker-invocationtimeoutseconds": str(run),
            },
        )
        if response.status_code != 202:
            raise _refused(response)
        return (
            response.headers["x-amzn-sagemaker-outputlocation"],
            response.headers["x-amzn-sagemaker-failurelocation"],
        )

    # --- Bedrock ---

    async def _bedrock(
        self, method: str, path: str, invalid: str, body: bytes = b""
    ) -> dict[str, Any]:
        response = await self._send(
            method,
            "bedrock",
            f"bedrock-runtime.{REGION}.amazonaws.com",
            path,
            {"content-type": "application/json"},
            body,
        )
        if response.status_code != 200:
            raise _refused(response, invalid)
        return response.json()

    async def start_video(self, token: str, model: str, order: dict[str, Any], uri: str) -> str:
        """영상을 맡기고 그 이름(ARN)을 돌려준다. token 이 같으면 여러 번 보내도 한 번만 만든다."""
        body = {
            "clientRequestToken": token,
            "modelId": model,
            "modelInput": order,
            "outputDataConfig": {"s3OutputDataConfig": {"s3Uri": uri}},
        }
        answer = await self._bedrock("POST", "/async-invoke", BAD_VIDEO, json.dumps(body).encode())
        return answer["invocationArn"]

    async def video_status(self, arn: str) -> tuple[str, str]:
        """InProgress, Completed, Failed 가운데 하나와, 영상이 놓이는 S3 의 폴더."""
        answer = await self._bedrock("GET", f"/async-invoke/{quote(arn, safe='')}", NO_ORDER)
        return answer["status"], answer["outputDataConfig"]["s3OutputDataConfig"]["s3Uri"]
