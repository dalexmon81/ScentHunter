"""Regression tests for already-decoded SQLAlchemy JSON values."""
import sys
import unittest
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


class AutomationStateReadTest(unittest.TestCase):
    def test_preserves_json_string_scalar(self):
        self.assertEqual(_get_state(_Session("truefalse"), "diagnosis_day", None),
                         "truefalse")

    def test_preserves_json_string_looking_like_object(self):
        value = '{"cursor": 7}'
        self.assertEqual(_get_state(_Session(value), "cursor", {}), value)

    def test_preserves_json_string_looking_like_invalid_json(self):
        value = '{"broken":'
        self.assertEqual(_get_state(_Session(value), "cursor:fill-holes", 0),
                         value)

    def test_preserves_valid_json_object(self):
        self.assertEqual(_get_state(_Session({"cursor": 7}), "cursor", {}),
                         {"cursor": 7})

    def test_preserves_json_number_and_boolean(self):
        self.assertEqual(_get_state(_Session(7), "number", 0), 7)
        self.assertIs(_get_state(_Session(False), "flag", True), False)

    def test_uses_default_only_for_null(self):
        self.assertEqual(_get_state(_Session(None), "missing", 0), 0)
