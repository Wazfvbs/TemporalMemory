"""Per-request retries shared by the model and embedding HTTP transports."""

import math


RETRYABLE_STATUSES = frozenset({408, 429, 502, 503, 504})


def is_retryable_status(status: int | None) -> bool:
    return status is not None and (status in RETRYABLE_STATUSES or 520 <= status <= 599)


class TransientFailure(Exception):
    """Carries the transport's public, credential-safe diagnostic."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


class BoundedRetries:
    def __init__(self, max_requests, max_retries, retry_backoff_seconds, sleep):
        if type(max_retries) is not int or max_retries < 0:
            raise ValueError("invalid_max_retries")
        if (type(retry_backoff_seconds) not in (int, float) or retry_backoff_seconds < 0
                or (isinstance(retry_backoff_seconds, float) and not math.isfinite(retry_backoff_seconds))):
            raise ValueError("invalid_retry_backoff_seconds")
        self.calls = 0
        self.max_requests = max_requests
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.sleep = sleep

    def _request_with_retries(self, reserve, send, budget_error):
        """reserve() returns an atomic sequence number or None when out of slots."""
        last_error = budget_error
        delay = min(10.0, self.retry_backoff_seconds)
        for attempt in range(self.max_retries + 1):
            sequence = reserve()
            if sequence is None:
                # A concurrent call may have taken the final slot during backoff.
                raise last_error from None
            try:
                return send(sequence, attempt)
            except TransientFailure as failure:
                last_error = failure.error
                if attempt >= self.max_retries or self.calls >= self.max_requests:
                    raise last_error from None
            self.sleep(delay)
            delay = min(10.0, delay * 2)
