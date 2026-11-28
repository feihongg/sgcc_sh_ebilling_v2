"""Regression tests for source isolation in main.py's run_task.

main.py imports browser and OCR packages at import time, so these tests parse
the file and execute only the refresh functions with stubbed dependencies:
no network, credentials, or browser.
"""

from __future__ import annotations

import ast
from pathlib import Path
import unittest
from unittest.mock import Mock

SCRIPTS = Path(__file__).parents[1] / "scripts"
FUNCTIONS = {"run_task", "_refresh_pdwly", "_refresh_shrq", "_refresh_sgcc"}
GLOBALS = {"BALANCE", "PUSHPLUS_TOKEN", "RECHARGE_NOTIFY"}

# One account per source, shaped like the tuples run_task unpacks.
WATER = (["w1"], [30.0], [20.0], [10.0], [90.0], [60.0], [30.0], ["2024-04"])
GAS = (["g1"], ["300"], ["42"], ["126.5"], ["2024-04"])
POWER = (["e1"], [12.5], ["2024-04-10"], [3], [600.0], [800], ["2024-04"], [30], [45.0])


def _load_run_task(log):
    """Return run_task's namespace: real constants and globals, logging replaced by the stub."""
    namespace = {"DataFetcher": object, "SensorUpdator": object, "logging": log, "traceback": Mock()}
    # const.py holds plain constants only, so it can be executed as is.
    exec(compile((SCRIPTS / "const.py").read_text(encoding="utf-8"), "const.py", "exec"), namespace)
    tree = ast.parse((SCRIPTS / "main.py").read_text(encoding="utf-8"))
    nodes: list[ast.stmt] = [
        node
        for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS)
        or (isinstance(node, ast.Assign) and {getattr(t, "id", None) for t in node.targets} <= GLOBALS)
    ]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "main.py", "exec"), namespace)
    return namespace


class RunTaskSourceIsolationTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.ns = _load_run_task(self.log)
        self.fetcher, self.updater = Mock(), Mock()
        self.fetcher.fetch_pdwly.return_value = WATER
        self.fetcher.fetch_shrq.return_value = GAS
        self.fetcher.fetch.return_value = POWER

    def written_sensors(self):
        return [call.args[0] for call in self.updater.update.call_args_list]

    def test_all_sources_refresh(self):
        self.ns["run_task"](self.fetcher, self.updater)

        written = set(self.written_sensors())
        for name in ("PDWLY_MONTHLY_USAGE_TOTAL_SENSOR_NAME", "SHRQ_BALANCE_SENSOR_NAME", "BALANCE_SENSOR_NAME"):
            self.assertIn(self.ns[name], written)
        self.log.error.assert_not_called()

    def test_failed_gas_does_not_skip_electricity(self):
        self.fetcher.fetch_shrq.return_value = None  # what DataFetcher.fetch_shrq returns on failure

        self.ns["run_task"](self.fetcher, self.updater)

        self.fetcher.fetch.assert_called_once()
        self.assertIn(self.ns["BALANCE_SENSOR_NAME"], self.written_sensors())
        self.log.error.assert_called_with("state-refresh task finished with failed sources: shanghai gas")


if __name__ == "__main__":
    unittest.main()
