"""Offline checks for captcha input decoding and complete click sequences."""

import ast
import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace
import unittest
from urllib.parse import quote_from_bytes, unquote_to_bytes
from unittest.mock import Mock


def load_solver():
    path = Path(__file__).resolve().parents[1] / "scripts" / "click_captcha_solver.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ClickCaptchaSolver")
    wanted = {"_download", "solve", "_parse_coordinates"}
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    cls.body = methods
    namespace = {"base64": base64, "json": json, "re": re, "unquote_to_bytes": unquote_to_bytes,
                 "Optional": __import__("typing").Optional, "List": list,
                 "Tuple": __import__("typing").Tuple,
                 "logger": SimpleNamespace(error=Mock()),
                 "requests": SimpleNamespace(get=Mock(side_effect=AssertionError("network used")))}
    exec(compile(ast.Module(body=[cls], type_ignores=[]), str(path), "exec"), namespace)
    return namespace["ClickCaptchaSolver"]()


class ClickCaptchaAuditTests(unittest.TestCase):
    def setUp(self):
        self.solver = load_solver()

    def test_data_uris_decode_base64_percent_escapes_and_raw_data(self):
        original = b"\xff\x00+test"
        encoded = quote_from_bytes(base64.b64encode(original), safe="")
        self.assertEqual(self.solver._download("data:image/png;base64," + encoded), original)
        self.assertEqual(self.solver._download("data:text/plain,hello%20world%2B"), b"hello world+")

    def test_bad_base64_does_not_fall_back_to_network(self):
        self.assertIsNone(self.solver._download("data:image/png;base64,%%%"))

    def test_incomplete_answer_is_not_submitted(self):
        self.solver._download = Mock(return_value=b"image")
        self.solver._split_strip = Mock(return_value=["a", "b", "c"])
        self.solver._find_all_icons = Mock(return_value=[(10, 10), (20, 20)])
        self.assertEqual(self.solver.solve("ref", "main", 100, 100), [])
        self.solver._find_all_icons.return_value = [(10, 10), (20, 20), (30, 30)]
        self.assertEqual(self.solver.solve("ref", "main", 100, 100), [(10, 10), (20, 20), (30, 30)])

    def test_unrelated_numbers_are_not_guessed_as_clicks(self):
        self.assertEqual(self.solver._parse_coordinates("Error 123 456 789 012 345 678", 100, 100), [])
        self.assertEqual(self.solver._parse_coordinates('{"coords":[[0.1,0.2],[0.3,0.4],[0.5,0.6]]}', 100, 100),
                         [(10, 20), (30, 40), (50, 60)])


if __name__ == "__main__":
    unittest.main()
