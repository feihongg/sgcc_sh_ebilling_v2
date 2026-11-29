"""Offline regression tests for national-grid month selection and year keys."""

import ast
import re
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace


def load_helpers():
    path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {
        "_normalize_grid_month",
        "_grid_month_sort_key",
        "_latest_grid_month_values",
        "_grid_query_year",
        "_duplicate_user_suffixes",
    }
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {"re": re, "datetime": datetime}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class GridDataAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = load_helpers()

    def test_dom_months_sort_by_numeric_month(self):
        latest = self.helpers["_latest_grid_month_values"](
            ["2025-09", "2025-12"], ["9", "12"], ["90", "120"]
        )
        self.assertEqual(latest, ("12", "120"))

    def test_missing_value_is_not_replaced_by_month_label(self):
        latest = self.helpers["_latest_grid_month_values"](
            ["2025-12"], [None], [None]
        )
        self.assertEqual(latest, (None, None))

    def test_zero_is_a_valid_measurement(self):
        latest = self.helpers["_latest_grid_month_values"](
            ["2025-12"], ["0"], [0]
        )
        self.assertEqual(latest, ("0", 0))

    def test_legacy_dom_label_keeps_selected_previous_year(self):
        normalize = self.helpers["_normalize_grid_month"]
        self.assertEqual(normalize("9月1日-9月30日", 2025), "2025-09")
        self.assertEqual(normalize("2025/12", 2024), "2025-12")

    def test_previous_year_is_used_only_after_picker_selection(self):
        choose_year = self.helpers["_grid_query_year"]
        january = datetime(2025, 1, 10)
        self.assertEqual(choose_year(january), 2025)
        self.assertEqual(choose_year(january, previous_year_selected=True), 2024)

    def test_duplicate_suffixes_are_detected_without_renaming_entities(self):
        duplicates = self.helpers["_duplicate_user_suffixes"](
            ["1000000001234", "2000000001234", "3000000009876"]
        )
        self.assertEqual(duplicates, {"1234"})

    def test_empty_account_options_raise_retryable_error(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DataFetcher")
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "_choose_current_userid")
        error_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RetryableGridFetchError")
        namespace = {
            "time": SimpleNamespace(sleep=lambda _: None),
            "logging": SimpleNamespace(error=lambda *args: None, warning=lambda *args: None, info=lambda *args: None),
            "RetryableGridFetchError": type("RetryableGridFetchError", (Exception,), {}),
            "_redact_identifier": lambda value: "***",
        }
        exec(compile(ast.Module(body=[error_class, method], type_ignores=[]), str(path), "exec"), namespace)
        DataFetcher = type("DataFetcher", (), {"_choose_current_userid": namespace["_choose_current_userid"]})
        fetcher = DataFetcher()
        fetcher.RETRY_WAIT_TIME_OFFSET_UNIT = 0
        fetcher._page = SimpleNamespace(
            query_selector_all=lambda selector: [] if selector != ".el-select" else [object()],
        )
        fetcher._click_button = lambda *args: None
        fetcher._get_visible_user_options = lambda: []
        with self.assertRaises(namespace["RetryableGridFetchError"]):
            fetcher._choose_current_userid(0, "1234567890123")

    def test_multi_account_unknown_selection_is_rejected(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DataFetcher")
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "_choose_current_userid")
        namespace = {
            "time": SimpleNamespace(sleep=lambda _: None),
            "logging": SimpleNamespace(error=lambda *args: None, warning=lambda *args: None, info=lambda *args: None),
            "RetryableGridFetchError": type("RetryableGridFetchError", (Exception,), {}),
            "_redact_identifier": lambda value: "***",
        }
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), namespace)
        DataFetcher = type("DataFetcher", (), {"_choose_current_userid": namespace["_choose_current_userid"]})
        fetcher = DataFetcher()
        fetcher.RETRY_WAIT_TIME_OFFSET_UNIT = 0
        fetcher._page = SimpleNamespace(
            query_selector_all=lambda selector: [] if selector != ".el-select" else [object()],
        )
        fetcher._click_button = lambda *args: None
        fetcher._get_visible_user_options = lambda: [SimpleNamespace(click=lambda: None)]
        fetcher._get_current_userid = lambda: ""
        with self.assertRaises(namespace["RetryableGridFetchError"]):
            fetcher._choose_current_userid(0, "1234567890123", require_validation=True)

    def test_second_page_switch_failure_is_rejected_for_multiple_accounts(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DataFetcher")
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "_get_all_data")
        namespace = {
            "time": SimpleNamespace(sleep=lambda _: None),
            "logging": SimpleNamespace(error=lambda *args: None, warning=lambda *args: None, info=lambda *args: None),
            "ELECTRIC_USAGE_URL": "https://example.invalid/usage",
            "RetryableGridFetchError": type("RetryableGridFetchError", (Exception,), {}),
            "GridEntitySuffixCollisionError": type("GridEntitySuffixCollisionError", (Exception,), {}),
            "_redact_identifier": lambda value: "***",
        }
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), namespace)
        DataFetcher = type("DataFetcher", (), {"_get_all_data": namespace["_get_all_data"]})
        fetcher = DataFetcher()
        fetcher.RETRY_WAIT_TIME_OFFSET_UNIT = 0
        fetcher._user_name_map = {}
        fetcher._page = SimpleNamespace(goto=lambda *_: None)
        fetcher._get_electric_balance = lambda: 1
        fetcher._choose_current_userid = lambda *args, **kwargs: (_ for _ in ()).throw(
            namespace["RetryableGridFetchError"]("switch failed"))
        with self.assertRaises(namespace["RetryableGridFetchError"]):
            fetcher._get_all_data("1234567890123", 1, require_validation=True)

    def test_annual_and_monthly_query_years_are_stored_separately(self):
        source = (Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py").read_text(encoding="utf-8")
        self.assertIn("self._last_grid_yearly_query_year = str(query_year)", source)
        self.assertIn("self._last_grid_month_query_year = str(query_year)", source)
        self.assertIn('getattr(self, "_last_grid_yearly_query_year", None)', source)
        self.assertIn('getattr(self, "_last_grid_month_query_year", None)', source)

    def test_all_account_failure_exception_is_not_fatal_runtime_error(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        error_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RetryableGridFetchError")
        namespace = {}
        exec(compile(ast.Module(body=[error_class], type_ignores=[]), str(path), "exec"), namespace)
        retry_error = namespace["RetryableGridFetchError"]
        self.assertTrue(issubclass(retry_error, Exception))
        self.assertFalse(issubclass(retry_error, RuntimeError))

    def test_entity_suffix_collision_has_separate_non_retry_error(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        error_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "GridEntitySuffixCollisionError")
        namespace = {}
        exec(compile(ast.Module(body=[error_class], type_ignores=[]), str(path), "exec"), namespace)
        collision_error = namespace["GridEntitySuffixCollisionError"]
        self.assertTrue(issubclass(collision_error, Exception))
        self.assertFalse(issubclass(collision_error, RuntimeError))


if __name__ == "__main__":
    unittest.main()
