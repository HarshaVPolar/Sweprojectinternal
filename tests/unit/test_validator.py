"""Unit tests for domain input validation."""

from typing import Any

import pytest

from ytmcp.config import load_settings
from ytmcp.domain.input_validator import (
    MAX_INPUT_LEN,
    normalise_channel_ref,
    normalise_video_id,
    validate_playlist_request,
)
from ytmcp.errors import ErrorCode, InvalidId, InvalidParameter
from ytmcp.models import ChannelRef

pytestmark = pytest.mark.unit

VID = "dQw4w9WgXcQ"
UCID = "UC" + "a" * 22


@pytest.mark.parametrize(
    "raw",
    [
        VID,
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "http://youtube.com/watch?v=dQw4w9WgXcQ&t=10s",
        "https://m.youtube.com/watch?feature=share&v=dQw4w9WgXcQ",
        "youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ?t=30",
        "youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://youtube.com/embed/dQw4w9WgXcQ?rel=0",
        "HTTPS://WWW.YOUTUBE.COM/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ/extra",
    ],
)
def test_video_valid(raw: str) -> None:
    assert normalise_video_id(raw) == VID


def test_video_valid_other_id() -> None:
    assert normalise_video_id("a-b_c-d_e-f") == "a-b_c-d_e-f"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "abc",
        "dQw4w9WgXcQx",
        "dQw4w9WgXcQ ",
        " dQw4w9WgXcQ",
        "dQw4w9WgXc!",
        "dQw4w9WgXc\n",
        "https://evil.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
        "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
        "https://user:pass@youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com:8080/watch?v=dQw4w9WgXcQ",
        "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
        "javascript:alert(1)",
        "https://youtube.com/watch",
        "https://youtube.com/watch?v=short",
        "https://youtube.com/watch?x=dQw4w9WgXcQ",
        "https://youtube.com/playlist?list=PLabc",
        "https://youtube.com/live/dQw4w9WgXcQ",
        "https://youtube.com/shorts/",
        "https://youtu.be/",
        "https://youtu.be/%64Qw4w9WgXcQ",
        "https://[::1",
        "'; DROP TABLE videos;--",
        "a" * 5000,
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&x=" + "a" * 2100,
        12345,
        None,
        b"dQw4w9WgXcQ",
    ],
)
def test_video_invalid(raw: Any) -> None:
    with pytest.raises(InvalidId) as exc_info:
        normalise_video_id(raw)  # type: ignore[arg-type]
    assert exc_info.value.code == ErrorCode.INVALID_ID


def test_max_len() -> None:
    assert MAX_INPUT_LEN == load_settings(env={}).limits.max_input_len
    assert MAX_INPUT_LEN == 2048


@pytest.mark.parametrize(
    ("raw", "expected_kind", "expected_val"),
    [
        (UCID, "id", UCID),
        ("@math", "handle", "@math"),
        ("@3blue1brown", "handle", "@3blue1brown"),
        ("@a.b_c-d", "handle", "@a.b_c-d"),
        ("https://www.youtube.com/channel/" + UCID, "id", UCID),
        ("https://www.youtube.com/channel/" + UCID + "/featured", "id", UCID),
        ("https://youtube.com/@3blue1brown", "handle", "@3blue1brown"),
        ("https://m.youtube.com/@3blue1brown/videos", "handle", "@3blue1brown"),
        ("https://www.youtube.com/user/khanacademy", "username", "khanacademy"),
        ("https://www.youtube.com/c/3blue1brown", "custom", "3blue1brown"),
        ("youtube.com/c/Name", "custom", "Name"),
    ],
)
def test_channel_valid(raw: str, expected_kind: str, expected_val: str) -> None:
    ref = normalise_channel_ref(raw)
    assert isinstance(ref, ChannelRef)
    assert ref.kind == expected_kind
    assert ref.value == expected_val


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "UCshort",
        "@ab",
        "@" + "a" * 31,
        "@bad handle",
        "mathchan",
        "https://youtu.be/" + UCID,
        "https://evil.com/@math",
        "https://www.youtube.com/channel/UCshort",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/user/",
        "https://www.youtube.com/c/" + "a" * 101,
        "https://www.youtube.com/@ab",
        "https://user@www.youtube.com/@math",
        "https://www.youtube.com:8080/@math",
        "ftp://www.youtube.com/@math",
        "@math ",
        None,
        5,
    ],
)
def test_channel_invalid(raw: Any) -> None:
    with pytest.raises(InvalidId) as exc_info:
        normalise_channel_ref(raw)  # type: ignore[arg-type]
    assert exc_info.value.code == ErrorCode.INVALID_ID


def test_playlist_valid() -> None:
    req1 = validate_playlist_request(
        {
            "topic": "linear algebra",
            "total_duration": 7200,
            "max_video_duration": 1200,
            "language": "en",
        }
    )
    assert req1.topic == "linear algebra"
    assert req1.total_duration_s == 7200
    assert req1.max_video_duration_s == 1200
    assert req1.language == "en"
    assert req1.visibility == "private"
    assert req1.tolerance_pct == 5
    assert req1.title is None

    req2 = validate_playlist_request(
        {
            "topic": "linear algebra",
            "total_duration": 7200,
            "max_video_duration": 1200,
            "language": "en",
            "title": "T",
            "visibility": "unlisted",
            "tolerance_pct": 10,
        }
    )
    assert req2.title == "T"
    assert req2.visibility == "unlisted"
    assert req2.tolerance_pct == 10

    # Edge cases
    req3 = validate_playlist_request(
        {
            "topic": "math",
            "total_duration": 300,
            "max_video_duration": 60,
            "language": "en",
        }
    )
    assert req3.total_duration_s == 300
    assert req3.max_video_duration_s == 60

    req4 = validate_playlist_request(
        {
            "topic": "math",
            "total_duration": 86400,
            "max_video_duration": 86400,
            "language": "en",
        }
    )
    assert req4.total_duration_s == 86400
    assert req4.max_video_duration_s == 86400

    req5 = validate_playlist_request(
        {
            "topic": "a" * 200,
            "total_duration": 1000,
            "max_video_duration": 500,
            "language": "en",
            "title": "b" * 150,
            "tolerance_pct": 0,
        }
    )
    assert req5.topic == "a" * 200
    assert req5.title == "b" * 150
    assert req5.tolerance_pct == 0

    req6 = validate_playlist_request(
        {
            "topic": "math",
            "total_duration": 1000,
            "max_video_duration": 500,
            "language": "en",
            "tolerance_pct": 50,
            "title": None,
        }
    )
    assert req6.tolerance_pct == 50
    assert req6.title is None


@pytest.mark.parametrize(
    ("payload", "expected_param"),
    [
        ({"x": 1}, "x"),
        (
            {"total_duration": 7200, "max_video_duration": 1200, "language": "en"},
            "topic",
        ),
        (
            {"topic": "math", "max_video_duration": 1200, "language": "en"},
            "total_duration",
        ),
        (
            {"topic": "math", "total_duration": 7200, "language": "en"},
            "max_video_duration",
        ),
        (
            {"topic": "math", "total_duration": 7200, "max_video_duration": 1200},
            "language",
        ),
        (
            {
                "topic": "math",
                "total_duration": "7200",
                "max_video_duration": 1200,
                "language": "en",
            },
            "total_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200.0,
                "max_video_duration": 1200,
                "language": "en",
            },
            "total_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": True,
                "max_video_duration": 1200,
                "language": "en",
            },
            "total_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": None,
                "max_video_duration": 1200,
                "language": "en",
            },
            "total_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": True,
                "language": "en",
            },
            "max_video_duration",
        ),
        (
            {
                "topic": 5,
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": 5,
            },
            "language",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
                "title": 5,
            },
            "title",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
                "visibility": "secret",
            },
            "visibility",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "eng",
            },
            "language",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "EN",
            },
            "language",
        ),
        (
            {
                "topic": "",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "a" * 201,
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "math\nphysics",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "math\x00physics",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "math\u200bphysics",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
            },
            "topic",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
                "title": "title\x01test",
            },
            "title",
        ),
        (
            {
                "topic": "math",
                "total_duration": 299,
                "max_video_duration": 1200,
                "language": "en",
            },
            "total_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 59,
                "language": "en",
            },
            "max_video_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 7201,
                "language": "en",
            },
            "max_video_duration",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
                "tolerance_pct": 51,
            },
            "tolerance_pct",
        ),
        (
            {
                "topic": "math",
                "total_duration": 7200,
                "max_video_duration": 1200,
                "language": "en",
                "tolerance_pct": True,
            },
            "tolerance_pct",
        ),
    ],
)
def test_playlist_invalid(payload: Any, expected_param: str) -> None:
    with pytest.raises(InvalidParameter) as exc_info:
        validate_playlist_request(payload)
    assert exc_info.value.code == ErrorCode.INVALID_PARAMETER
    assert expected_param in str(exc_info.value)


def test_playlist_invalid_non_mapping() -> None:
    with pytest.raises(InvalidParameter) as exc_info:
        validate_playlist_request([1, 2, 3])  # type: ignore[arg-type]
    assert exc_info.value.code == ErrorCode.INVALID_PARAMETER


# --- H2 mutation testing: cases the surviving mutants showed were untested ---------------

_BASE = {"topic": "linear algebra", "total_duration": 7200, "max_video_duration": 1200}


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (
            {"total_duration": 10},
            "Parameter 'total_duration' is invalid: Input should be greater than or equal to 300",
        ),
        (
            {"max_video_duration": 10},
            "Parameter 'max_video_duration' is invalid: "
            "Input should be greater than or equal to 60",
        ),
        (
            {"title": "t" * 200},
            "Parameter 'title' is invalid: String should have at most 150 characters",
        ),
        (
            {"tolerance_pct": 99},
            "Parameter 'tolerance_pct' is invalid: Input should be less than or equal to 50",
        ),
        ({"visibility": 5}, "Parameter 'visibility' is invalid: Must be a string"),
    ],
)
def test_playlist_error_names_the_user_facing_parameter(
    extra: dict[str, Any], message: str
) -> None:
    with pytest.raises(InvalidParameter) as err:
        validate_playlist_request({**_BASE, "language": "en", **extra})
    assert str(err.value.message) == message


def test_playlist_visibility_none_means_the_default() -> None:
    req = validate_playlist_request({**_BASE, "language": "en", "visibility": None})
    assert req.visibility == "private"


def test_input_of_exactly_the_maximum_length_passes_the_length_check() -> None:
    with pytest.raises(InvalidId) as err:
        normalise_video_id("a" * MAX_INPUT_LEN)
    assert "maximum length" not in err.value.message
    with pytest.raises(InvalidId, match="maximum length"):
        normalise_video_id("a" * (MAX_INPUT_LEN + 1))


def test_a_blank_first_v_parameter_is_refused() -> None:
    with pytest.raises(InvalidId, match="Missing or empty 'v'"):
        normalise_video_id("https://www.youtube.com/watch?v=&v=dQw4w9WgXcQ")


def test_shorts_id_may_start_and_end_with_x() -> None:
    assert normalise_video_id("https://www.youtube.com/shorts/Xbcdefghi_X") == "Xbcdefghi_X"
