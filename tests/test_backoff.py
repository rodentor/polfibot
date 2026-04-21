"""
test_backoff.py — Tests for exponential backoff on HTTP 429.
Uses unittest.mock to simulate API responses without network calls.
"""
import pytest
from unittest.mock import MagicMock, patch, call
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ai_rewriter import _ai_call_with_backoff


def _make_response(status_code: int, json_body: dict = None, headers: dict = None):
    """Build a minimal mock requests.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_body or {}
    if status_code >= 400:
        from requests.exceptions import HTTPError
        resp.raise_for_status.side_effect = HTTPError(f"HTTP {status_code}")
    else:
        resp.raise_for_status.return_value = None
    return resp


class TestBackoff:

    def test_success_on_first_attempt(self):
        """No retries needed — 200 on first call."""
        mock_requests = MagicMock()
        mock_requests.post.return_value = _make_response(200, {"ok": True})

        result = _ai_call_with_backoff(
            mock_requests, "http://test", {}, {}, timeout=5, max_retries=3
        )
        assert mock_requests.post.call_count == 1
        assert result.status_code == 200

    @patch("ai_rewriter._time.sleep", return_value=None)  # don't actually sleep
    def test_retries_on_429(self, mock_sleep):
        """Should retry on 429 and succeed on second attempt."""
        mock_requests = MagicMock()
        mock_requests.post.side_effect = [
            _make_response(429, headers={"Retry-After": "1"}),
            _make_response(200, {"ok": True}),
        ]

        result = _ai_call_with_backoff(
            mock_requests, "http://test", {}, {}, timeout=5, max_retries=3
        )
        assert mock_requests.post.call_count == 2
        assert result.status_code == 200

    @patch("ai_rewriter._time.sleep", return_value=None)
    def test_exponential_wait_doubles(self, mock_sleep):
        """Each retry wait should double (1s → 2s → 4s)."""
        mock_requests = MagicMock()
        mock_requests.post.side_effect = [
            _make_response(429, headers={}),
            _make_response(429, headers={}),
            _make_response(429, headers={}),
            _make_response(200, {"ok": True}),
        ]

        _ai_call_with_backoff(
            mock_requests, "http://test", {}, {}, timeout=5, max_retries=4
        )

        sleep_calls = [c.args[0] for c in mock_sleep.call_args_list]
        # Waits should be 1, 2, 4 (doubling)
        assert sleep_calls == [1, 2, 4], f"Expected [1,2,4], got {sleep_calls}"

    @patch("ai_rewriter._time.sleep", return_value=None)
    def test_raises_after_max_retries(self, mock_sleep):
        """After max_retries 429 responses, must raise."""
        from requests.exceptions import HTTPError
        mock_requests = MagicMock()
        mock_requests.post.return_value = _make_response(429, headers={})
        # The final call (after retries exhausted) raises via raise_for_status
        mock_requests.post.return_value.raise_for_status.side_effect = HTTPError("429")

        with pytest.raises(HTTPError):
            _ai_call_with_backoff(
                mock_requests, "http://test", {}, {}, timeout=5, max_retries=2
            )

    def test_non_429_error_raises_immediately(self):
        """A 500 error must NOT retry — raise immediately."""
        from requests.exceptions import HTTPError
        mock_requests = MagicMock()
        mock_requests.post.return_value = _make_response(500)

        with pytest.raises(HTTPError):
            _ai_call_with_backoff(
                mock_requests, "http://test", {}, {}, timeout=5, max_retries=3
            )

        # Should only be called once (no retry on 500)
        assert mock_requests.post.call_count == 1

    @patch("ai_rewriter._time.sleep", return_value=None)
    def test_retry_after_header_respected(self, mock_sleep):
        """Retry-After header value should be used as minimum wait."""
        mock_requests = MagicMock()
        mock_requests.post.side_effect = [
            _make_response(429, headers={"Retry-After": "5"}),
            _make_response(200, {}),
        ]

        _ai_call_with_backoff(
            mock_requests, "http://test", {}, {}, timeout=5, max_retries=3
        )

        # Retry-After=5 should override the initial delay of 1
        sleep_calls = [c.args[0] for c in mock_sleep.call_args_list]
        assert sleep_calls[0] == 5, f"Expected 5s wait, got {sleep_calls[0]}"
