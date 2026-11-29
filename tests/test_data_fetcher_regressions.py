"""Behavioral regression tests for the Shanghai gas account fixes.

The upstream module imports browser and OCR packages at import time.  These
tests parse and execute only the two pure helper functions that are used by
the real bill-query path, so they need no network, credentials, or browser.
"""

from __future__ import annotations

import ast
import math
import re
from pathlib import Path
import types
import unittest


SOURCE = Path(__file__).parents[1] / "scripts" / "data_fetcher.py"


def _load_helpers():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
    names = {
        "_build_shrq_bill_query",
        "_write_shrq_bill_slot",
        "_optional_bill_number",
        "_safe_bill_money",
        "_select_shrq_bills",
        "_bill_period_sort_key",
        "_pdwly_bill_sort_key",
        "_normalise_pdwly_bill",
    }
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {
        "time": types.SimpleNamespace(time=lambda: 1_700_000_000),
        "math": math,
        "re": re,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)
    return (
        namespace["_build_shrq_bill_query"],
        namespace["_write_shrq_bill_slot"],
        namespace["_select_shrq_bills"],
        namespace["_normalise_pdwly_bill"],
    )


class DataFetcherRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SOURCE.read_text(encoding="utf-8")
        build_query, write_slot, select_bills, normalise_water = _load_helpers()
        cls.build_query = staticmethod(build_query)
        cls.write_slot = staticmethod(write_slot)
        cls.select_bills = staticmethod(select_bills)
        cls.normalise_water = staticmethod(normalise_water)

    def test_bill_query_uses_account_company_code(self) -> None:
        query = self.build_query({"accountId": "acct-1", "companyCode": "SH"}, timestamp=123)
        self.assertEqual(query["customerId"], "acct-1")
        self.assertEqual(query["companyCode"], "SH")
        self.assertEqual(query["timestamp"], 123)

    def test_bill_query_rejects_missing_company_code(self) -> None:
        with self.assertRaisesRegex(ValueError, "companyCode"):
            self.build_query({"accountId": "acct-legacy"}, timestamp=123)

    def test_bill_selection_filters_placeholders_and_picks_latest(self) -> None:
        bills = self.select_bills([
            {"billYM": "2025-02", "readDate": "2025-02-20", "money": "--"},
            {"billYM": "2024-12", "readDate": "2024-12-20", "money": "12.50"},
            {"billYM": "2025-01", "readDate": "2025-01-20", "money": "9.00"},
            {"billYM": "2025-03", "money": "8.00"},
        ])
        self.assertEqual([bill["billYM"] for bill in bills], ["2025-02", "2025-01", "2024-12"])
        self.assertIsNone(bills[0]["money"])
        missing_fee = self.select_bills([
            {"billYM": "2025-04", "readDate": "2025-04-20", "money": ""},
        ])
        self.assertIsNone(missing_fee[0]["money"])

    def test_bill_selection_compares_unpadded_months_numerically(self) -> None:
        bills = self.select_bills([
            {"billYM": "2024-9", "readDate": "2024-09-20", "money": "9"},
            {"billYM": "2024-10", "readDate": "2024-10-20", "money": "10"},
        ])
        self.assertEqual(bills[0]["billYM"], "2024-10")

    def test_water_total_prefers_official_sum_and_latest_date(self) -> None:
        rows = [
            {"YEAR": "2025", "MONTH": "2", "WATERNUM": "3", "DIRTYNUM": "1",
             "WATERFEE": "4", "DIRTYFEE": "1", "SUMPAY": "9.5", "COPYMETERDATE": "2025-02-20"},
            {"YEAR": "2024", "MONTH": "12", "WATERNUM": "2", "DIRTYNUM": "1",
             "WATERFEE": "3", "DIRTYFEE": "1", "SUMPAY": "4", "COPYMETERDATE": "2024-12-20"},
        ]
        newest = sorted(rows, key=self._sort_key)[-1]
        normalised = self.normalise_water(newest)
        self.assertEqual(normalised["date"], "2025-02")
        self.assertEqual(normalised["sumpay"], 9.5)
        self.assertEqual(normalised["_charge_total"], 9.5)

    def test_water_missing_component_does_not_become_zero(self) -> None:
        normalised = self.normalise_water({
            "YEAR": "2025", "MONTH": "2", "WATERNUM": "3", "DIRTYNUM": "1",
            "WATERFEE": "", "DIRTYFEE": "", "SUMPAY": "9.5",
        })
        self.assertIsNone(normalised["waterfee"])
        self.assertIsNone(normalised["dirtyfee"])
        self.assertEqual(normalised["sumpay"], 9.5)
        newest_bad = self.normalise_water({
            "YEAR": "2025", "MONTH": "3", "WATERNUM": "unknown", "DIRTYNUM": "1",
            "WATERFEE": "4", "DIRTYFEE": "", "SUMPAY": "5",
        })
        self.assertEqual(newest_bad["date"], "2025-03")
        self.assertIsNone(newest_bad["waternum"])
        self.assertIsNone(newest_bad["_usage_total"])
        self.assertEqual(newest_bad["sumpay"], 5.0)

    def test_latest_malformed_gas_or_water_row_is_not_replaced(self) -> None:
        gas = self.select_bills([
            {"billYM": "2025-03", "readDate": "2025-03-20", "money": "bad"},
            {"billYM": "2025-02", "readDate": "2025-02-20", "money": "8.00"},
        ])
        self.assertEqual(gas[0]["billYM"], "2025-03")
        self.assertIsNone(gas[0]["money"])

        water = [
            {"YEAR": "2025", "MONTH": "3", "WATERNUM": "bad", "DIRTYNUM": "1",
             "WATERFEE": "4", "DIRTYFEE": "1", "SUMPAY": ""},
            {"YEAR": "2025", "MONTH": "2", "WATERNUM": "2", "DIRTYNUM": "1",
             "WATERFEE": "3", "DIRTYFEE": "1", "SUMPAY": "4"},
        ]
        newest = sorted(water, key=self._sort_key)[-1]
        self.assertEqual(self.normalise_water(newest)["date"], "2025-03")

    @staticmethod
    def _sort_key(row):
        year = str(row.get("YEAR") or "")
        month = int(row.get("MONTH") or 0)
        return year, month, str(row.get("COPYMETERDATE") or "")

    def test_failed_first_account_does_not_shift_successful_second_account(self) -> None:
        yearly = [None, None]
        usage = [None, None]
        charge = [None, None]
        month = [None, None]

        # First account represents a non-0000 response: the real path leaves
        # its preallocated slot untouched.
        first_response = {"resultCode": "1001", "bills": []}
        if first_response["resultCode"] == "0000":
            self.write_slot(yearly, usage, charge, month, 0, first_response["bills"])

        second_response = {
            "resultCode": "0000",
            "bills": [
                {
                    "yearConsumption": "987",
                    "consumption": "42",
                    "money": "126.50",
                    "billYM": "2024-04",
                }
            ],
        }
        if second_response["resultCode"] == "0000":
            self.assertTrue(
                self.write_slot(yearly, usage, charge, month, 1, second_response["bills"])
            )

        self.assertEqual(yearly, [None, "987"])
        self.assertEqual(usage, [None, "42"])
        self.assertEqual(charge, [None, "126.50"])
        self.assertEqual(month, [None, "2024-04"])

    def test_real_query_path_calls_both_helpers(self) -> None:
        self.assertIn("query_data = _build_shrq_bill_query(user)", self.text)
        self.assertIn("_write_shrq_bill_slot(", self.text)

    def test_source_compiles(self) -> None:
        compile(self.text, str(SOURCE), "exec")


if __name__ == "__main__":
    unittest.main()
