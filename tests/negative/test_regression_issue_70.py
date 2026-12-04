"""Regression for issue #70: a disabled YouTube Data API must say how to fix it.

Seen in the live OAuth trial: YouTube answered 403 accessNotConfigured (SERVICE_DISABLED) and ytmcp
reported UPSTREAM_ERROR "Try again shortly", although retrying cannot help. The error code stays
UPSTREAM_ERROR (no build-contract change); message and next step name the cause and the fix.
"""

import pytest

from ytmcp.errors import ErrorCode
from ytmcp.providers.transport import translate_api_error

pytestmark = pytest.mark.negative

DISABLED = {
    "error": {
        "code": 403,
        "message": "YouTube Data API v3 has not been used in project 123 before or it is disabled.",
        "errors": [{"reason": "accessNotConfigured", "domain": "usageLimits"}],
        "status": "PERMISSION_DENIED",
        "details": [{"reason": "SERVICE_DISABLED"}],
    }
}


def test_regression_issue_70_disabled_api_says_enable_it() -> None:
    err = translate_api_error(403, DISABLED)
    assert err.code == ErrorCode.UPSTREAM_ERROR
    assert "YouTube Data API v3 is not enabled" in err.message
    assert "Enable YouTube Data API v3" in err.next_step
    assert "Try again shortly" not in err.next_step


def test_regression_issue_70_other_upstream_errors_keep_the_default() -> None:
    err = translate_api_error(500, {"error": {"errors": [{"reason": "backendError"}]}})
    assert err.code == ErrorCode.UPSTREAM_ERROR
    assert err.next_step == "Try again shortly; partial progress is reported if any."
