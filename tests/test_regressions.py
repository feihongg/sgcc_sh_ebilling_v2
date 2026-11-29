"""Offline regression tests for the isolated V2 migration.

These tests execute only pure helpers or use fakes.  They never contact the
utility providers, load credentials, or launch a browser.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import logging
import math
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
import types
import unittest


ROOT = Path(__file__).parents[1]
FETCHER_SOURCE = ROOT / "scripts" / "data_fetcher.py"
MAIN_SOURCE = ROOT / "scripts" / "main.py"
UPDATER_SOURCE = ROOT / "scripts" / "sensor_updator.py"
GAS_MAIN_SOURCE = ROOT / "scripts" / "shgas_main.py"
NOTIFY_SOURCE = ROOT / "scripts" / "notify.py"


def _load_helpers():
    tree = ast.parse(FETCHER_SOURCE.read_text(encoding="utf-8"))
    names = (
        "_build_shrq_bill_query",
        "_write_shrq_bill_slot",
        "_optional_bill_number",
        "_safe_bill_money",
        "_write_pdwly_bill_slot",
        "_parse_pdwly_ids",
        "_safe_table_name",
    )
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    namespace = {
        "time": types.SimpleNamespace(time=lambda: 1_700_000_000),
        "json": __import__("json"),
        "ast": ast,
        "re": __import__("re"),
        "hashlib": hashlib,
        "math": math,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(FETCHER_SOURCE), "exec"), namespace)
    return tuple(namespace[name] for name in names)


class GasQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (
            build_query,
            write_slot,
            _optional_bill_number,
            _safe_bill_money,
            write_water_slot,
            parse_ids,
            safe_table_name,
        ) = _load_helpers()
        cls.build_query = staticmethod(build_query)
        cls.write_slot = staticmethod(write_slot)
        cls.write_water_slot = staticmethod(write_water_slot)
        cls.parse_ids = staticmethod(parse_ids)
        cls.safe_table_name = staticmethod(safe_table_name)

    def test_company_code_is_account_specific_and_missing_is_rejected(self):
        self.assertEqual(
            self.build_query({"accountId": "acct-a", "companyCode": "SH"}, timestamp=123),
            {"customerId": "acct-a", "companyCode": "SH", "origin": "PC", "timestamp": 123},
        )
        with self.assertRaisesRegex(ValueError, "companyCode"):
            self.build_query({"accountId": "acct-b"}, timestamp=123)

    def test_failed_first_account_keeps_second_account_slot(self):
        yearly = [None, None]
        usage = [None, None]
        charge = [None, None]
        month = [None, None]
        self.assertFalse(self.write_slot(yearly, usage, charge, month, 0, []))
        self.assertTrue(
            self.write_slot(
                yearly,
                usage,
                charge,
                month,
                1,
                [{"yearConsumption": "987", "consumption": "42", "money": "126.50", "billYM": "2024-04"}],
            )
        )
        self.assertEqual(yearly, [None, "987"])
        self.assertEqual(usage, [None, "42"])
        self.assertEqual(charge, [None, "126.50"])
        self.assertEqual(month, [None, "2024-04"])

    def test_pdwly_ids_are_literals_not_code(self):
        self.assertEqual(self.parse_ids('["a", 2]'), ["a", 2])
        with self.assertRaises(ValueError):
            self.parse_ids("__import__('os').system('echo unsafe')")

    def test_failed_first_water_account_keeps_second_account_slot(self):
        slots = [[None, None] for _ in range(7)]
        empty = [[] for _ in range(7)]
        self.assertFalse(self.write_water_slot(*slots, 0, *empty))
        values = [["total"], ["water"], ["dirty"], ["charge"], ["water-charge"], ["dirty-charge"], ["2024-04"]]
        self.assertTrue(self.write_water_slot(*slots, 1, *values))
        self.assertEqual([slot[0] for slot in slots], [None] * 7)
        self.assertEqual([slot[1] for slot in slots], [value[0] for value in values])

    def test_table_name_is_sanitized(self):
        name = self.safe_table_name("shrq_bill", "acct-1/2")
        expected_hash = hashlib.sha256("acct-1/2".encode("utf-8")).hexdigest()[:10]
        self.assertEqual(name, f"shrq_billacct_1_2_{expected_hash}")
        self.assertNotEqual(name, self.safe_table_name("shrq_bill", "acct_1_2"))
        self.assertEqual(self.safe_table_name("shrq_bill", "123_456"), "shrq_bill123_456")


class HAMappingTests(unittest.TestCase):
    def test_multi_account_suffix_sanitizes_account_dict(self):
        tree = ast.parse(MAIN_SOURCE.read_text(encoding="utf-8"))
        node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "_entity_suffix"
        )
        namespace = {"re": __import__("re")}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(MAIN_SOURCE), "exec"), namespace)
        suffix = namespace["_entity_suffix"]
        self.assertEqual(suffix({"accountId": "acct-1/2"}, True, 0), "_acct_1_2")

    def test_pr_main_contains_correct_gas_mapping(self):
        text = MAIN_SOURCE.read_text(encoding="utf-8")
        self.assertIn("SHRQ_BALANCE_SENSOR_NAME + profix, None, month_charge_list[i]", text)
        self.assertIn("SHRQ_MONTHLY_USAGE_SENSOR_NAME + profix, month_list[i], month_usage_list[i]", text)
        self.assertIn("SHRQ_YEARLY_USAGE_SENSOR_NAME + profix, None, yearly_usage_list[i]", text)

    def test_pr_main_does_not_swap_gas_values(self):
        text = MAIN_SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("SHRQ_BALANCE_SENSOR_NAME + profix, None, month_usage_list[i]", text)
        self.assertNotIn("SHRQ_MONTHLY_USAGE_SENSOR_NAME + profix, month_list[i], month_charge_list[i]", text)


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class FakeRequests:
    class HTTPError(Exception):
        pass

    def __init__(self, status_code):
        self.status_code = status_code
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse(self.status_code)


def _load_updater(fake_requests):
    tree = ast.parse(UPDATER_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
        and getattr(node, "name", "") in {"_request_timeout", "SensorUpdator"}
    ]
    namespace = {
        "requests": fake_requests,
        "os": os,
        "logging": logging,
        "datetime": __import__("datetime").datetime,
        "timedelta": __import__("datetime").timedelta,
        "SUPERVISOR_URL": "http://supervisor/core",
        "API_PATH": "/api/states/",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(UPDATER_SOURCE), "exec"), namespace)
    return namespace["SensorUpdator"]


class HAUpdaterTests(unittest.TestCase):
    def test_update_uses_timeout_and_raises_on_non_2xx(self):
        fake = FakeRequests(503)
        updater_cls = _load_updater(fake)
        updater = updater_cls.__new__(updater_cls)
        updater.base_url = "http://ha.local"
        updater.token = "synthetic-token"
        with self.assertRaises(FakeRequests.HTTPError):
            updater.update("sensor.synthetic", None, 12.5, "CNY")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0][1]["timeout"], 30.0)

    def test_update_accepts_success(self):
        fake = FakeRequests(200)
        updater_cls = _load_updater(fake)
        updater = updater_cls.__new__(updater_cls)
        updater.base_url = "http://ha.local"
        updater.token = "synthetic-token"
        updater.update("sensor.synthetic", None, 12.5, "CNY")
        self.assertEqual(fake.calls[0][1]["json"]["state"], 12.5)


class GasEntrypointCompatibilityTests(unittest.TestCase):
    def test_gas_entrypoint_supports_both_updater_constructors(self):
        tree = ast.parse(GAS_MAIN_SOURCE.read_text(encoding="utf-8"))
        node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "_build_sensor_updator"
        )
        namespace = {"inspect": inspect, "os": os, "Any": object}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(GAS_MAIN_SOURCE), "exec"), namespace)
        build = namespace["_build_sensor_updator"]

        class NewUpdater:
            def __init__(self):
                self.kind = "new"

        class OldUpdater:
            def __init__(self, base_url, token):
                self.kind = (base_url, token)

        os.environ["HASS_URL"] = "http://synthetic-ha"
        os.environ["HASS_TOKEN"] = "synthetic-token"
        self.assertEqual(build(NewUpdater).kind, "new")
        self.assertEqual(build(OldUpdater).kind, ("http://synthetic-ha", "synthetic-token"))

    def test_gas_fetcher_does_not_hide_unrelated_constructor_errors(self):
        tree = ast.parse(GAS_MAIN_SOURCE.read_text(encoding="utf-8"))
        node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "_build_fetcher"
        )
        namespace = {"os": os, "LOGGER": logging.getLogger("test"), "Any": object}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(GAS_MAIN_SOURCE), "exec"), namespace)
        build = namespace["_build_fetcher"]

        class BrokenFetcher:
            def __init__(self, *args):
                raise ValueError("synthetic database configuration error")

        os.environ.update({
            "SHRQ_PHONE_NUMBER": "synthetic-phone",
            "SHRQ_PASSWORD": "synthetic-password",
            "RETRY_TIMES_LIMIT": "1",
            "RETRY_WAIT_TIME_OFFSET_UNIT": "1",
            "DRIVER_IMPLICITY_WAIT_TIME": "1",
            "LOGIN_EXPECTED_TIME": "1",
        })
        with self.assertRaises(ValueError):
            build(BrokenFetcher)


class DatabaseTests(unittest.TestCase):
    def test_sqlite_storage_uses_parameters_and_safe_table_names(self):
        scripts = str(ROOT / "scripts")
        sys.path.insert(0, scripts)
        try:
            import db  # type: ignore

            with tempfile.TemporaryDirectory() as directory:
                path = str(Path(directory) / "synthetic.db")
                old_name = os.environ.get("DB_NAME")
                os.environ["DB_NAME"] = path
                try:
                    store = db.SqliteDB()
                    self.assertTrue(store.connect_user_db("account-'unsafe"))
                    store.upsert_user("account-'unsafe", "user'", "name'with quote")
                    store.insert_daily_data({"date": "2024-01-01", "total_usage": 1.25})
                    store.close_connect()
                    connection = sqlite3.connect(path)
                    try:
                        table = "dailyaccount__unsafe"
                        self.assertEqual(connection.execute(f"SELECT usage FROM {table}").fetchone()[0], 1.25)
                        self.assertEqual(
                            connection.execute("SELECT value FROM dataaccount__unsafe").fetchone()[0],
                            "account-'unsafe|user'|name'with quote",
                        )
                    finally:
                        connection.close()
                finally:
                    if old_name is None:
                        os.environ.pop("DB_NAME", None)
                    else:
                        os.environ["DB_NAME"] = old_name
        finally:
            sys.path.remove(scripts)


class FakeMySQLCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))

    def close(self):
        pass


class FakeMySQLConnection:
    def __init__(self):
        self.cursor_obj = FakeMySQLCursor()
        self.commit_count = 0

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.commit_count += 1

    def is_connected(self):
        return True


class MySQLDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scripts = str(ROOT / "scripts")
        sys.path.insert(0, scripts)
        try:
            import db  # type: ignore
            cls.db = db
        finally:
            sys.path.remove(scripts)

    def setUp(self):
        self.connection = FakeMySQLConnection()
        self.store = self.db.MysqlDB()
        self.store._conn = self.connection
        self.store.table_name = "daily_synthetic"
        self.store.table_expand_name = "data_synthetic"

    def test_mysql_converts_shared_qmark_writes_and_keeps_values_bound(self):
        dangerous_value = "name'); DROP TABLE data_synthetic; --"
        self.store.upsert_user("acct", "user", dangerous_value)
        sql, params = self.connection.cursor_obj.calls[-1]
        self.assertEqual(sql, "REPLACE INTO data_synthetic VALUES(%s, %s)")
        self.assertEqual(params, ("user_info", f"acct|user|{dangerous_value}"))
        self.assertNotIn(dangerous_value, sql)
        self.assertEqual(self.connection.commit_count, 1)

    def test_mysql_preserves_existing_percent_s_and_converts_cleanup_parameter(self):
        self.store._execute("SELECT * FROM data_synthetic WHERE value=%s AND note='?'", ("safe",))
        sql, params = self.connection.cursor_obj.calls[-1]
        self.assertEqual(sql, "SELECT * FROM data_synthetic WHERE value=%s AND note='?'")
        self.assertEqual(params, ("safe",))

        old_retention = os.environ.get("DATA_RETENTION_DAYS")
        os.environ["DATA_RETENTION_DAYS"] = "30"
        try:
            self.store.cleanup_old_data()
        finally:
            if old_retention is None:
                os.environ.pop("DATA_RETENTION_DAYS", None)
            else:
                os.environ["DATA_RETENTION_DAYS"] = old_retention
        sql, params = self.connection.cursor_obj.calls[-1]
        self.assertIn("INTERVAL %s DAY", sql)
        self.assertEqual(params, (30,))


class NotificationSafetyTests(unittest.TestCase):
    def test_pushplus_uses_https_and_timeout_without_logging_identifier(self):
        text = NOTIFY_SOURCE.read_text(encoding="utf-8")
        self.assertIn('"https://www.pushplus.plus/send"', text)
        self.assertIn("timeout=15", text)
        self.assertNotIn("http://www.pushplus.plus/send", text)
        self.assertNotIn("f\"用户 {user_id}", text)


if __name__ == "__main__":
    unittest.main()
