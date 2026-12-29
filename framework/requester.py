import asyncio
import json
import logging
import time
from collections.abc import Callable, Container, Iterable, Mapping
from typing import Any, TypeVar

import allure
import httpx
from pydantic import BaseModel, ValidationError

from framework.masking import (
    build_masked_curl,
    mask_data,
    mask_headers,
    mask_json_text,
    mask_string,
    mask_url,
)

ModelT = TypeVar("ModelT", bound=BaseModel)

_RETRY_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_TRANSIENT_STATUSES = frozenset({502, 503, 504})

logger = logging.getLogger("ledgerflow.qa.http")


class UnexpectedStatusError(AssertionError):
    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ContractValidationError(AssertionError):
    pass


def _status_ok(actual: int, expected: int | Container[int]) -> bool:
    return actual == expected if isinstance(expected, int) else actual in expected


def _is_retry_safe(method: str, headers: Mapping[str, str] | None) -> bool:
    if method.upper() in _RETRY_SAFE_METHODS:
        return True
    return headers is not None and any(
        k.lower() == "idempotency-key" and bool(v.strip()) for k, v in headers.items()
    )


def _masked_body_obj(raw_text: str, secrets: Iterable[str]) -> Any:
    if not raw_text:
        return ""
    try:
        return mask_data(json.loads(raw_text), secrets)
    except (json.JSONDecodeError, TypeError):
        return mask_string(raw_text, secrets)


class AsyncRequester:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        max_retries: int = 2,
        retry_backoff: float = 0.1,
        extra_secrets: Iterable[str] = (),
    ) -> None:
        self._client = client
        self._max_retries = max(0, max_retries)
        self._retry_backoff = max(0.0, retry_backoff)
        self._secrets: set[str] = {s for s in extra_secrets if len(s) >= 4}

    def register_secret(self, secret: str) -> None:
        if len(secret) >= 4:
            self._secrets.add(secret)

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        expected_status: int | Container[int] | None = None,
        allow_retries: bool | None = None,
    ) -> httpx.Response:
        verb = method.upper()
        req_headers = dict(headers) if headers else {}
        retry = _is_retry_safe(verb, req_headers) if allow_retries is None else allow_retries
        attempts = (1 + self._max_retries) if retry else 1
        secrets = tuple(self._secrets)

        title = f"HTTP {verb} {mask_url(url, secrets)}"
        with allure.step(title):
            response: httpx.Response | None = None
            t0 = time.perf_counter()

            for i in range(attempts):
                try:
                    response = await self._client.request(
                        verb,
                        url,
                        params=params,
                        json=json_body,
                        headers=req_headers,
                    )
                except httpx.TransportError as exc:
                    if i + 1 < attempts:
                        await asyncio.sleep(self._retry_backoff * (2**i))
                        continue
                    safe_err = mask_string(str(exc), secrets)
                    raise httpx.TransportError(
                        f"{title} failed after {attempts} attempt(s): {safe_err}"
                    ) from None

                if response.status_code in _TRANSIENT_STATUSES and i + 1 < attempts:
                    await asyncio.sleep(self._retry_backoff * (2**i))
                    continue
                break

            assert response is not None
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            curl_cmd = build_masked_curl(response.request, secrets)

            logger.info(
                "%s -> %d (%.1f ms) | %s", title, response.status_code, elapsed_ms, curl_cmd
            )
            allure.attach(curl_cmd, "Request cURL", allure.attachment_type.TEXT)
            allure.attach(
                json.dumps(
                    {
                        "status_code": response.status_code,
                        "elapsed_ms": round(elapsed_ms, 2),
                        "headers": mask_headers(dict(response.headers), secrets),
                        "body": _masked_body_obj(response.text, secrets),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                f"Response {response.status_code}",
                allure.attachment_type.JSON,
            )

            if expected_status is not None and not _status_ok(
                response.status_code, expected_status
            ):
                body_text = mask_json_text(response.text, secrets)
                safe_url = mask_url(str(response.request.url), secrets)
                raise UnexpectedStatusError(
                    f"Unexpected status for {verb} {safe_url}: expected {expected_status}, "
                    f"got {response.status_code}.\nResponse: {body_text}\ncURL: {curl_cmd}",
                    status_code=response.status_code,
                )
            return response

    async def request_model(
        self,
        method: str,
        url: str,
        *,
        response_model: type[ModelT],
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        expected_status: int | Container[int] | None = 200,
        allow_retries: bool | None = None,
    ) -> ModelT:
        resp = await self.request(
            method,
            url,
            params=params,
            json_body=json_body,
            headers=headers,
            expected_status=expected_status,
            allow_retries=allow_retries,
        )
        return self.parse_response(resp, response_model.model_validate)

    def parse_response[T](self, response: httpx.Response, validate: Callable[[Any], T]) -> T:
        """Apply the same error handling to single models, lists and responses with metadata."""
        secrets = tuple(self._secrets)
        endpoint = mask_url(str(response.request.url), secrets)
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ContractValidationError(
                f"Expected JSON from {endpoint}: {mask_string(response.text, secrets)}"
            ) from None

        try:
            return validate(payload)
        except ValidationError as exc:
            errors = exc.errors(include_input=False, include_url=False, include_context=False)
            details = mask_string(json.dumps(errors, indent=2), secrets)
            raise ContractValidationError(
                f"Contract validation failed for {endpoint}:\n{details}\n"
                f"Payload: {mask_json_text(response.text, secrets)}"
            ) from None
