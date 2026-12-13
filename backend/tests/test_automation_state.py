"""Regression tests for already-decoded SQLAlchemy JSON values."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.workers.automation import _get_state  # noqa: E402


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


def test_get_state_preserves_json_string_scalar():
    # PostgreSQL JSON driver returns JSON string scalars as Python str.
    assert _get_state(_Session("truefalse"), "diagnosis_day", None) == "truefalse"


def test_get_state_preserves_json_string_looking_like_object():
    value = '{"cursor": 7}'
    assert _get_state(_Session(value), "cursor", {}) == value


def test_get_state_preserves_json_string_looking_like_invalid_json():
    value = '{"broken":'
    assert _get_state(_Session(value), "cursor:fill-holes", 0) == value


def test_get_state_preserves_valid_json_object():
    assert _get_state(_Session({"cursor": 7}), "cursor", {}) == {"cursor": 7}


def test_get_state_preserves_json_number_and_boolean():
    assert _get_state(_Session(7), "number", 0) == 7
    assert _get_state(_Session(False), "flag", True) is False


def test_get_state_uses_default_only_for_null():
    assert _get_state(_Session(None), "missing", 0) == 0
