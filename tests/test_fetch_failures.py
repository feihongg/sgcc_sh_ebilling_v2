"""Offline tests for gas/water error propagation and truthful logging."""

import ast
import logging
from pathlib import Path
import unittest
from unittest.mock import Mock


def load_fetcher():
    path = Path(__file__).resolve().parents[1] / "scripts" / "data_fetcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DataFetcher")
    names = {"fetch_shrq", "_fetch_shrq", "fetch_pdwly", "_fetch_pdwly", "_get_shrq_data"}
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = {"logging": logging, "time": Mock(), "requests": Mock()}
    exec(compile(ast.Module(body=[cls], type_ignores=[]), str(path), "exec"), ns)
    return ns["DataFetcher"]()


class FetchFailureTests(unittest.TestCase):
    def test_provider_errors_propagate_without_success_logs(self):
        for source in ("shrq", "pdwly"):
            with self.subTest(source=source):
                fetcher = load_fetcher()
                setattr(fetcher, "_get_" + source + "_data", Mock(side_effect=ValueError("synthetic")))
                with self.assertLogs(level="INFO") as logs:
                    with self.assertRaisesRegex(ValueError, "synthetic"):
                        getattr(fetcher, "fetch_" + source)()
                self.assertFalse(any("已完成" in line or "successfully" in line for line in logs.output))

    def test_success_result_is_forwarded(self):
        for source in ("shrq", "pdwly"):
            fetcher = load_fetcher()
            expected = (["fake"], [1])
            setattr(fetcher, "_get_" + source + "_data", Mock(return_value=expected))
            self.assertEqual(getattr(fetcher, "fetch_" + source)(), expected)

    def test_failed_gas_login_raises_after_retries(self):
        fetcher = load_fetcher()
        fetcher.REQUEST_TIMEOUT = 30
        fetcher.REQUEST_TIMEOUT = 1
        environment = fetcher._get_shrq_data.__globals__
        environment["time"].time.return_value = 123
        environment["requests"].get.return_value.status_code = 503
        with self.assertRaisesRegex(RuntimeError, "重试上限"):
            fetcher.fetch_shrq()
        self.assertEqual(environment["requests"].get.call_count, 5)


if __name__ == "__main__":
    unittest.main()
