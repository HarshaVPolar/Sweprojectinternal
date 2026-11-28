"""Fuzz property tests for domain input validation."""

import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ytmcp.domain.input_validator import (
    normalise_channel_ref,
    normalise_video_id,
    validate_playlist_request,
)
from ytmcp.errors import InvalidId, InvalidParameter
from ytmcp.models import ChannelRef, PlaylistRequest

pytestmark = pytest.mark.security

PREFIXES = [
    "https://youtu.be/",
    "https://www.youtube.com/watch?v=",
    "youtube.com/@",
    "",
]

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_KINDS = {"id", "handle", "username", "custom"}


@settings(max_examples=200, deadline=None)
@given(text=st.text(), prefix=st.sampled_from(PREFIXES))
def test_fuzz_normalise_video_id(text: str, prefix: str) -> None:
    raw = prefix + text
    try:
        result = normalise_video_id(raw)
    except InvalidId:
        pass
    else:
        assert isinstance(result, str)
        assert VIDEO_ID_PATTERN.fullmatch(result) is not None


@settings(max_examples=200, deadline=None)
@given(text=st.text(), prefix=st.sampled_from(PREFIXES))
def test_fuzz_normalise_channel_ref(text: str, prefix: str) -> None:
    raw = prefix + text
    try:
        ref = normalise_channel_ref(raw)
    except InvalidId:
        pass
    else:
        assert isinstance(ref, ChannelRef)
        assert ref.kind in CHANNEL_KINDS
        assert len(ref.value) >= 1


dict_keys = st.text(max_size=20)
dict_values = st.none() | st.booleans() | st.integers() | st.text(max_size=30)
playlist_dict_strategy = st.dictionaries(keys=dict_keys, values=dict_values, max_size=8)


@settings(max_examples=200, deadline=None)
@given(payload=playlist_dict_strategy)
def test_fuzz_validate_playlist_request(payload: dict[str, object]) -> None:
    try:
        req = validate_playlist_request(payload)
    except InvalidParameter:
        pass
    else:
        assert isinstance(req, PlaylistRequest)
