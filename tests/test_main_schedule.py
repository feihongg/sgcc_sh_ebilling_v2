"""Offline regressions for source scheduling and account entity isolation."""

import ast
import hashlib
import logging
import os
from pathlib import Path
import re
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_main_helpers():
    path = ROOT / "scripts" / "main.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wanted = {"_entity_suffix", "_entity_suffixes", "_fetch_configured_gas",
              "run_auxiliary_sources", "run_grid_task", "run_task",
              "republish_or_fetch"}
    nodes = [node for node in tree.body
             if isinstance(node, ast.FunctionDef) and node.name in wanted]
    namespace = {
        "DataFetcher": object,
        "SensorUpdator": object,
        "GridEntitySuffixCollisionError": type("GridEntitySuffixCollisionError", (Exception,), {}),
        "logging": logging,
        "traceback": SimpleNamespace(print_exc=Mock()),
        "re": re,
        "hashlib": hashlib,
        "PDWLY_MONTHLY_USAGE_TOTAL_SENSOR_NAME": "water_usage_total",
        "PDWLY_MONTHLY_USAGE_WATER_SENSOR_NAME": "water_usage",
        "PDWLY_MONTHLY_USAGE_DIRTY_SENSOR_NAME": "water_dirty",
        "PDWLY_MONTHLY_CHARGE_TOTAL_SENSOR_NAME": "water_charge_total",
        "PDWLY_MONTHLY_CHARGE_WATER_SENSOR_NAME": "water_charge",
        "PDWLY_MONTHLY_CHARGE_DIRTY_SENSOR_NAME": "water_dirty_charge",
        "SHRQ_BALANCE_SENSOR_NAME": "gas_balance",
        "SHRQ_MONTHLY_USAGE_SENSOR_NAME": "gas_usage",
        "SHRQ_YEARLY_USAGE_SENSOR_NAME": "gas_yearly",
        "BALANCE_UNIT": "CNY",
        "USAGE_UNIT_CUBE": "m3",
        "RETRY_TIMES_LIMIT": 1,
        "sys": SimpleNamespace(exit=Mock(side_effect=AssertionError("unexpected exit"))),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class MainSchedulingTests(unittest.TestCase):
    def test_grid_suffix_collision_does_not_retry_login(self):
        ns = load_main_helpers()
        ns["RETRY_TIMES_LIMIT"] = 5
        fetcher = SimpleNamespace(fetch=Mock(side_effect=ns["GridEntitySuffixCollisionError"]("synthetic")))
        ns["run_grid_task"](fetcher)
        self.assertEqual(fetcher.fetch.call_count, 1)

    def test_colliding_sanitized_ids_get_distinct_suffixes(self):
        ns = load_main_helpers()
        suffixes = ns["_entity_suffixes"](["acct-a", "acct_a"])
        expected = ["_acct_a_" + hashlib.sha256(value.encode()).hexdigest()[:8]
                    for value in ("acct-a", "acct_a")]
        self.assertEqual(suffixes, expected)
        self.assertEqual(ns["_entity_suffixes"](["acct-a", "acct_b"]),
                         ["_acct_a", "_acct_b"])

    def test_collision_suffix_is_stable_when_provider_order_changes(self):
        ns = load_main_helpers()
        first = dict(zip(("acct-a", "acct_a"), ns["_entity_suffixes"](["acct-a", "acct_a"])))
        second_values = ns["_entity_suffixes"](["acct_a", "acct-a"])
        second = dict(zip(("acct_a", "acct-a"), second_values))
        self.assertEqual(first, second)

    def test_duplicate_account_id_is_rejected(self):
        ns = load_main_helpers()
        with self.assertRaisesRegex(ValueError, "重复户号"):
            ns["_entity_suffixes"](["acct-a", "acct-a"])

    def test_case_only_suffix_collision_is_disambiguated(self):
        ns = load_main_helpers()
        values = ["ABC", "abc"]
        actual = ns["_entity_suffixes"](values)
        expected = ["_" + value + "_" + hashlib.sha256(value.encode()).hexdigest()[:8]
                    for value in values]
        self.assertEqual(actual, expected)

    def test_valid_grid_cache_does_not_login_to_auxiliary_providers(self):
        ns = load_main_helpers()

        class Fetcher:
            shrq_username = "phone"
            shrq_password = "password"

            def __init__(self):
                self.calls = []

            def fetch(self):
                self.calls.append("grid")

            def fetch_pdwly(self):
                self.calls.append("water")

            def fetch_shrq(self):
                self.calls.append("gas")

        class Updater:
            def __init__(self):
                self.calls = []

            def republish(self):
                self.calls.append("republish")
                return True

        fetcher = Fetcher()
        updater = Updater()
        ns["republish_or_fetch"](updater, fetcher)
        self.assertEqual(fetcher.calls, [])
        self.assertEqual(updater.calls, ["republish"])

    def test_run_task_refreshes_auxiliaries_before_grid(self):
        ns = load_main_helpers()

        class Fetcher:
            shrq_username = "phone"
            shrq_password = "password"

            def __init__(self):
                self.calls = []

            def fetch_pdwly(self):
                self.calls.append("water")
                return (["water-1"], [1], [1], [0], [2], [1], [1], ["2024-01"])

            def fetch_shrq(self):
                self.calls.append("gas")
                return (["gas-1"], [3], [2], [4], ["2024-01"])

            def fetch(self):
                self.calls.append("grid")

        class Updater:
            def update(self, *args, **kwargs):
                pass

        fetcher = Fetcher()
        ns["run_task"](fetcher, Updater())
        self.assertEqual(fetcher.calls, ["water", "gas", "grid"])


def load_shgas_helpers():
    path = ROOT / "scripts" / "shgas_main.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wanted = {"_account_id", "_account_suffixes", "_build_fetcher", "_scheduled_sync"}
    nodes = [node for node in tree.body
             if isinstance(node, ast.FunctionDef) and node.name in wanted]
    namespace = {
        "Any": object,
        "Mapping": dict,
        "Sequence": list,
        "os": os,
        "re": re,
        "hashlib": hashlib,
        "sync_once": Mock(side_effect=RuntimeError("synthetic")),
        "LOGGER": Mock(),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class ShgasScheduleTests(unittest.TestCase):
    def test_scheduled_failure_is_logged_and_does_not_escape(self):
        ns = load_shgas_helpers()
        ns["_scheduled_sync"](object(), object(), object(), object())
        ns["LOGGER"].error.assert_called_once()

    def test_shgas_suffix_collision_is_disambiguated(self):
        ns = load_shgas_helpers()
        expected = ["_a_b_" + hashlib.sha256(value.encode()).hexdigest()[:8]
                    for value in ("a-b", "a_b")]
        self.assertEqual(ns["_account_suffixes"](["a-b", "a_b"]), expected)

    def test_shgas_duplicate_account_id_is_rejected(self):
        ns = load_shgas_helpers()
        with self.assertRaisesRegex(ValueError, "重复户号"):
            ns["_account_suffixes"](["acct-a", "acct-a"])

    def test_gas_only_fallback_initializes_network_timeout(self):
        ns = load_shgas_helpers()

        class MissingBrowserFetcher:
            def __init__(self, *args):
                raise RuntimeError("chromium is unavailable")

        env = {
            "SHRQ_PHONE_NUMBER": "synthetic-phone",
            "SHRQ_PASSWORD": "synthetic-password",
            "RETRY_TIMES_LIMIT": "1",
            "RETRY_WAIT_TIME_OFFSET_UNIT": "1",
            "DRIVER_IMPLICITY_WAIT_TIME": "1",
            "LOGIN_EXPECTED_TIME": "1",
            "REQUEST_TIMEOUT": "invalid",
        }
        with patch.dict(os.environ, env, clear=False):
            fetcher = ns["_build_fetcher"](MissingBrowserFetcher)
        self.assertEqual(fetcher.REQUEST_TIMEOUT, 30)


if __name__ == "__main__":
    unittest.main()
