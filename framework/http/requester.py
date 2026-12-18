import asyncio
import json
import logging
import time
from collections.abc import Container, Iterable, Mapping
from typing import Any, TypeVar

import allure
import httpx
from pydantic import BaseModel, ValidationError

from framework.utils.curl import build_masked_curl
from framework.utils.masking import mask_data, mask_headers, mask_json_text, mask_string, mask_url

ModelT = TypeVar("ModelT", bound=BaseModel)

_SAFE_IDEMPOTENT_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_TRANSIENT_STATUS_CODES: frozenset[int] = frozenset({502, 503, 504})

logger = logging.getLogger("ledgerflow.qa.http")


class UnexpectedStatusError(AssertionError):
    """Raised when HTTP response status code does not match expected_status."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ContractValidationError(AssertionError):
    """Raised when HTTP response JSON violates the expected Pydantic contract model."""


def _matches_expected_status(actual: int, expected: int | Container[int]) -> bool:
    if isinstance(expected, int):
        return actual == expected
    return actual in expected


def _is_retry_safe(method: str, headers: Mapping[str, str] | None) -> bool:
    if method.upper() in _SAFE_IDEMPOTENT_METHODS:
        return True
    if headers is not None:
        return any(k.lower() == "idempotency-key" and bool(v.strip()) for k, v in headers.items())
    return False


def _parse_masked_body_object(raw_text: str, extra_secrets: Iterable[str]) -> Any:
    if not raw_text:
        return ""
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return mask_string(raw_text, extra_secrets=extra_secrets)
    return mask_data(parsed, extra_secrets=extra_secrets)


class AsyncRequester:
    """Async HTTP client wrapper with masking, retries, Allure steps, and Pydantic validation."""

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
        self._extra_secrets: set[str] = {s for s in extra_secrets if s}

    def register_secret(self, secret: str) -> None:
        if secret and len(secret) >= 4:
            self._extra_secrets.add(secret)

    async def request_raw(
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
        upper_method = method.upper()
        merged_headers = dict(headers) if headers is not None else {}
        retry_enabled = (
            _is_retry_safe(upper_method, merged_headers) if allow_retries is None else allow_retries
        )
        max_attempts = (1 + self._max_retries) if retry_enabled else 1
        secrets_snapshot = tuple(self._extra_secrets)

        step_title = f"HTTP {upper_method} {mask_url(url, secrets_snapshot)}"
        with allure.step(step_title):
            response: httpx.Response | None = None
            last_transport_exc: httpx.TransportError | None = None
            start_ts = time.perf_counter()

            for attempt in range(max_attempts):
                try:
                    response = await self._client.request(
                        method=upper_method,
                        url=url,
                        params=params,
                        json=json_body,
                        headers=merged_headers,
                    )
                except httpx.TransportError as exc:
                    last_transport_exc = exc
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(self._retry_backoff * (2**attempt))
                        continue
                    safe_err = mask_string(str(exc), secrets_snapshot)
                    raise httpx.TransportError(
                        f"HTTP {upper_method} {mask_url(url, secrets_snapshot)} failed after "
                        f"{max_attempts} attempt(s): {safe_err}"
                    ) from None

                if response.status_code in _TRANSIENT_STATUS_CODES and attempt + 1 < max_attempts:
                    await asyncio.sleep(self._retry_backoff * (2**attempt))
                    continue
                break

            assert response is not None or last_transport_exc is not None
            assert response is not None

            elapsed_ms = (time.perf_counter() - start_ts) * 1000.0
            masked_curl = build_masked_curl(response.request, extra_secrets=secrets_snapshot)
            masked_resp_text = mask_json_text(response.text, extra_secrets=secrets_snapshot)
            masked_resp_obj = _parse_masked_body_object(response.text, secrets_snapshot)
            masked_resp_headers = mask_headers(
                dict(response.headers),
                extra_secrets=secrets_snapshot,
            )

            logger.info(
                "%s -> %d (%.1f ms) | %s",
                step_title,
                response.status_code,
                elapsed_ms,
                masked_curl,
            )

            allure.attach(
                masked_curl,
                name="Request cURL (masked)",
                attachment_type=allure.attachment_type.TEXT,
            )
            response_dump = json.dumps(
                {
                    "status_code": response.status_code,
                    "elapsed_ms": round(elapsed_ms, 2),
                    "headers": masked_resp_headers,
                    "body": masked_resp_obj,
                },
                ensure_ascii=False,
                indent=2,
            )
            allure.attach(
                response_dump,
                name=f"Response {response.status_code} (masked)",
                attachment_type=allure.attachment_type.JSON,
            )

            if expected_status is not None and not _matches_expected_status(
                response.status_code,
                expected_status,
            ):
                safe_url = mask_url(str(response.request.url), secrets_snapshot)
                raise UnexpectedStatusError(
                    f"Unexpected status for {upper_method} {safe_url}: "
                    f"expected {expected_status}, got {response.status_code}.\n"
                    f"Response: {masked_resp_text}\n"
                    f"cURL: {masked_curl}",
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
        response = await self.request_raw(
            method=method,
            url=url,
            params=params,
            json_body=json_body,
            headers=headers,
            expected_status=expected_status,
            allow_retries=allow_retries,
        )
        secrets_snapshot = tuple(self._extra_secrets)
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            masked_body = mask_string(response.text, secrets_snapshot)
            raise ContractValidationError(
                f"Expected JSON body for {response_model.__name__}, got non-JSON: {masked_body}"
            ) from exc

        try:
            return response_model.model_validate(payload)
        except ValidationError as exc:
            masked_body = mask_json_text(response.text, secrets_snapshot)
            safe_errors = json.dumps(
                exc.errors(include_input=False, include_url=False),
                ensure_ascii=False,
                indent=2,
            )
            masked_err = mask_string(safe_errors, secrets_snapshot)
            raise ContractValidationError(
                f"Response contract validation failed for {response_model.__name__}:\n"
                f"{masked_err}\nPayload: {masked_body}"
            ) from None
