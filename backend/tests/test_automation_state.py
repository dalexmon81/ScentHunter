"""Regression tests for malformed JSONB automation state."""
from app.workers.automation import _get_state


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class _Session:
    def __init__(self, value):
        self.value = value

    def execute(self, *_args, **_kwargs):
        return _Result(self.value)


def test_get_state_preserves_plain_jsonb_string_scalar():
    # psycopg decodes a JSONB string scalar to a Python str; it is not
    # raw JSON text and must not be passed through json.loads again.
    assert _get_state(_Session("truefalse"), "diagnosis_day", None) == "truefalse"


def test_get_state_uses_default_for_invalid_json_fragment():
    assert _get_state(_Session('{"broken":'), "cursor:fill-holes", 0) == 0


def test_get_state_preserves_valid_json_text():
    assert _get_state(_Session('{"cursor": 7}'), "cursor", {}) == {"cursor": 7}


def test_get_state_preserves_driver_decoded_jsonb():
    assert _get_state(_Session({"cursor": 7}), "cursor", {}) == {"cursor": 7}


def test_get_state_preserves_plain_state_token():
    assert _get_state(_Session("2026-12-13"), "diagnosis_day", None) == "2026-12-13"
