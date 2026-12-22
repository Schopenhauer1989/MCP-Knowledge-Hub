import httpx

from ..contracts import ContractError


def http_failure(
    exc: httpx.HTTPError | httpx.InvalidURL,
    stage: str,
    trace_id: str,
    *,
    streaming: bool = False,
) -> ContractError:
    if isinstance(exc, httpx.InvalidURL):
        code, message = "REQUEST_REJECTED", "invalid endpoint"
    elif isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code == 429:
            code, message = "RATE_LIMITED", "rate limited"
        elif exc.response.is_server_error:
            code, message = "SERVICE_UNAVAILABLE", "service unavailable"
        else:
            code, message = "REQUEST_REJECTED", "request rejected"
    elif isinstance(exc, httpx.TimeoutException):
        code, message = "TIMEOUT", "timed out"
    elif streaming and not isinstance(exc, httpx.ConnectError):
        code, message = "STREAM_INTERRUPTED", "stream interrupted"
    else:
        code, message = "CONNECTION_FAILED", "connection failed"
    operation = "Generation" if stage == "generation" else "Embedding"
    return ContractError(
        code=code,
        stage=stage,
        trace_id=trace_id,
        retryable=code != "REQUEST_REJECTED",
        safe_message=f"{operation} {message}",
    )
