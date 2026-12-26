import json
import unittest
from pathlib import Path

from report import prepare, screen, shortages

DATA = Path(__file__).resolve().parents[1] / "data"


class Demonstration(unittest.TestCase):
    def setUp(self):
        self.csv = (DATA / "sales.csv").read_bytes()
        self.r = prepare(self.csv)

    def test_owner_and_growth(self):
        r = self.r
        self.assertEqual((r["prev_revenue"], r["revenue"], r["orders"]), (100000, 108000, 147))
        self.assertIn("80 000 ₽ → 68 000 ₽ (-15%)", screen(r, "owner")[0])
        self.assertEqual([i["sku"] for i in r["items"] if i["growth"]], ["BOX-04"])
        self.assertEqual(sum(bool(i["flags"]) for i in r["items"]), 5)
        for day, expected in [(3, 65000), (5, 135000), (7, 205000)]:
            self.assertAlmostEqual(sum(x[2] for x in shortages(r, day)), expected)

    def test_one_cell_changes_action_but_not_sales_drop(self):
        r = prepare(self.csv.replace(b"10,5000,500,0", b"10,5000,500,120"))
        for report, flags in [(self.r, ["sold_out", "drop"]), (r, ["drop"])]:
            item = next(i for i in report["items"] if i["sku"] == "TOWEL-02")
            self.assertEqual(item["change"], -50)
            self.assertEqual(item["flags"], flags)
        self.assertIn("видимость", r["advice"]["actions"]["TOWEL-02"])
        self.assertNotEqual(self.r["advice"]["actions"]["TOWEL-02"], r["advice"]["actions"]["TOWEL-02"])

    def test_no_false_alarms(self):
        r = prepare((DATA / "stable.csv").read_bytes())
        self.assertFalse(r["advice"]["actions"])
        self.assertFalse(shortages(r, 7))
        self.assertIn("Отклонений", screen(r)[0])

    def test_every_button_after_save(self):
        report = json.loads(json.dumps(self.r))
        seen, todo = set(), ["manager"]
        while todo:
            view = todo.pop()
            if view in seen:
                continue
            seen.add(view)
            text, rows = screen(report, view)
            self.assertTrue(0 < len(text.encode("utf-16-le")) // 2 <= 4096)
            for row in rows:
                for _, command in row:
                    self.assertLessEqual(len((report["id"] + ":" + command).encode()), 64)
                    todo.append(command)
        self.assertTrue({"owner", "supply.7", "item.11", "all.1"} <= seen)
