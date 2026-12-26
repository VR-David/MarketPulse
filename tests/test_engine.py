import json
import unittest

from engine import analyze, comparisons, forecast


HEADER = "date,sku,orders,revenue,ads,stock\n"
FIRST = "2026-10-04,A,10,1000,100,100\n"
LAST = "2026-10-05,A,10,1000,100,90\n"


def product(*rows):
    data = HEADER + "".join(f"2026-10-{day:02d},A,{row}\n" for day, row in enumerate(rows, 1))
    return analyze(data.encode())["items"][0]


class AnalysisTests(unittest.TestCase):
    def test_daily_totals_and_weighted_drr(self):
        extra = "2026-10-04,B,5,500,0,50\n2026-10-05,B,9,3000,600,41\n"
        report = analyze((HEADER + LAST + extra + FIRST).encode("utf-8-sig"))
        self.assertEqual(report["date"], "2026-10-05")
        self.assertEqual((report["prev_orders"], report["orders"]), (15, 19))
        self.assertEqual((report["prev_revenue"], report["revenue"]), (1500, 4000))
        self.assertEqual(report["drr"], 17.5)
        self.assertEqual(report["items"][0]["name"], "A")
        json.dumps(report, allow_nan=False)

    def test_flags_at_thresholds(self):
        first = "10,1000,100,100"
        self.assertEqual(product(first, "10,1000,150,70")["flags"], [])
        self.assertEqual(product(first, "10,1000,150.01,30")["flags"], ["low", "high_drr"])
        self.assertEqual(product(first, "10,1000,100,29")["flags"], ["critical"])
        self.assertEqual(product(first, "7,700,70,0")["flags"], ["sold_out", "drop"])
        self.assertEqual(product(first, "0,0,20,100")["flags"], ["ad_waste", "drop"])

    def test_zero_denominators(self):
        item = product("0,0,0,100", "0,0,0,100")
        self.assertEqual(item["flags"], [])
        for key in ("cover", "change", "drr"):
            self.assertIsNone(item[key])
        self.assertEqual(forecast(item, 7), (0, 0))

    def test_only_last_three_days(self):
        item = product("99,9900,99,80", "10,1000,10,30", "20,2000,20,10", "10,1000,1,0")
        self.assertEqual(item["baseline"], 15)
        self.assertAlmostEqual(item["change"], -100 / 3)
        self.assertEqual(item["avg"], 40 / 3)

    def test_growth_requires_sample_price_ads_and_stock(self):
        first = "5,500,50,100"
        candidate = "6,570,57,75"
        self.assertTrue(product(first, first, candidate)["growth"])
        self.assertFalse(product(first, candidate)["growth"])
        for changed in ("6,569,50,75", "6,570,57,74", "6,570,58,75", "6,570,0,75", "5,500,50,75"):
            with self.subTest(changed=changed):
                self.assertFalse(product(first, first, changed)["growth"])
        self.assertFalse(product("4,400,40,90", first, candidate)["growth"])
        self.assertFalse(product("5,500,60,90", first, candidate)["growth"])

    def test_forecast_does_not_multiply_rounded_units_by_price(self):
        item = product("20,20000,0,100", "20,20000,0,80", "40,40000,0,40")
        self.assertEqual(forecast(item, 1), (0, 0))
        self.assertEqual(forecast(item, 3), (40, 40000))
        self.assertEqual(forecast(item, 7), (147, 146666.67))
        with self.assertRaises(ValueError):
            forecast(item, -1)

    def test_forecast_uses_weighted_price(self):
        item = product("1,100,0,3", "3,600,0,0")
        self.assertEqual(item["price"], 175)
        self.assertEqual(forecast(item, 1), (2, 350))


class ComparisonTests(unittest.TestCase):
    def test_stock_transitions_follow_report_order(self):
        rows = ("2026-10-04,A,0,0,0,5\n2026-10-05,A,0,0,0,0\n"
                "2026-10-04,B,0,0,0,0\n2026-10-05,B,0,0,0,0\n"
                "2026-10-04,C,0,0,0,0\n2026-10-05,C,0,0,0,9\n")
        report = analyze((HEADER + rows).encode())
        report["items"].reverse()
        original = json.dumps(report)
        self.assertEqual(comparisons(report), {
            "available": [0], "out": [1, 2], "ran_out": [2], "restocked": [0],
            "changed": [0, 2], "unchanged": [1], "unknown": [],
        })
        self.assertEqual(json.dumps(report), original)

    def test_each_field_compared_to_yesterday_only(self):
        previous = "10,500,40.12,60"
        variants = [previous, "11,500,40.12,60", "10,500.01,40.12,60", "10,500,40.13,60", "10,500,40.12,59"]
        items = [product("1,50,5,80", previous, row) for row in variants]
        self.assertEqual(items[0]["prev_ads"], 40.12)
        self.assertEqual(items[0]["prev_stock"], 60)
        groups = comparisons({"items": items})
        self.assertEqual(groups["changed"], [1, 2, 3, 4])
        self.assertEqual(groups["unchanged"], [0])
        self.assertEqual(groups["restocked"], [])

    def test_legacy_report_keeps_current_stock_without_inventing_history(self):
        items = [product("0,0,0,5", "0,0,0,0"), product("0,0,0,0", "0,0,0,5")]
        for item in items:
            del item["prev_stock"], item["prev_ads"]
        self.assertEqual(comparisons({"items": items}), {
            "available": [1], "out": [0], "ran_out": [], "restocked": [],
            "changed": [], "unchanged": [], "unknown": [0, 1],
        })


class CsvTests(unittest.TestCase):
    def test_excel_export(self):
        data = ("DATE;SKU;name;orders;revenue;ads;stock\r\n"
                "2026-10-04;B;Лампа;5;1 000,05;0;23\r\n"
                "2026-10-05;B;Лампа;4;1\xa0023,4;0;19\r\n")
        item = analyze(data.encode("cp1251"))["items"][0]
        self.assertEqual(item["name"], "Лампа")
        self.assertEqual((item["prev_revenue"], item["revenue"]), (1000.05, 1023.4))

    def test_reject_incomplete_history(self):
        for text, reason in [
            (FIRST, "два дня"),
            (FIRST + LAST.replace("-05", "-06"), r"Нет данных за 05\.10\.2026.*Добавьте"),
            (FIRST + LAST.replace(",A,", ",B,"), r"04\.10\.2026.*артикула B.*добавьте строку"),
        ]:
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, reason):
                analyze((HEADER + text).encode())

    def test_duplicate_identifies_article_day_and_fix(self):
        rows = [LAST.replace(",A,", f",BOX-{j},") for j in range(36)]
        with self.assertRaises(ValueError) as err:
            analyze((HEADER + "".join(rows) + rows[-1]).encode())
        text = str(err.exception)
        self.assertIn("Строка 38. Артикул BOX-35 за 05.10.2026", text)
        self.assertIn("оставьте одну строку", text)
        self.assertNotIn("sku", text.lower())

    def test_missing_header_mentions_column_names(self):
        with self.assertRaisesRegex(ValueError, r"Строка 1.*Расходы на рекламу \(ads\).*названия в скобках"):
            analyze(HEADER.replace("ads,", "").encode())

    def test_invalid_values_report_row(self):
        for invalid in ("nan", "inf", "1e10", "-1", "", "1.123", "12 34", "1000000000.01"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, r"Строка 3.*Выручка \(revenue\)"):
                analyze((HEADER + FIRST + LAST.replace("1000", invalid)).encode())
        for invalid in ("0.1", "1000001", "-1"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, r"Строка 3.*Остаток \(stock\)"):
                analyze((HEADER + FIRST + LAST.replace("90", invalid)).encode())

    def test_reject_bad_columns_and_date(self):
        for changed in (HEADER.replace("ads,", ""), HEADER.strip() + ",other\n", "date,sku,orders,revenue,ads,ads,stock\n"):
            with self.assertRaises(ValueError):
                analyze((changed + FIRST + LAST).encode())
        with self.assertRaisesRegex(ValueError, r"Строка 3.*Дата \(date\).*ГГГГ-ММ-ДД"):
            analyze((HEADER + FIRST + LAST.replace("-05", "-32")).encode())
        with self.assertRaisesRegex(ValueError, "Строка 3.*кавычки"):
            analyze((HEADER + FIRST + '"' + LAST).encode())

    def test_limit_products(self):
        rows = "".join(FIRST.replace(",A,", f",{i},") for i in range(101))
        with self.assertRaisesRegex(ValueError, "100 артикулов"):
            analyze((HEADER + rows).encode())
