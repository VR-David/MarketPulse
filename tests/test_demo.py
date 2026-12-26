import json
import unittest
from pathlib import Path

from report import prepare, screen, shortages, ad_share
from telegram_bot import headings

DATA = Path(__file__).resolve().parents[1] / "data"


class Demonstration(unittest.TestCase):
    def setUp(self):
        self.csv = (DATA / "sales.csv").read_bytes()
        self.r = prepare(self.csv)

    def test_owner_and_growth(self):
        r = self.r
        self.assertEqual((r["prev_revenue"], r["revenue"], r["orders"]), (100000, 108000, 147))
        self.assertIn("80 000 ₽ до 68 000 ₽. Это на 15% меньше", screen(r, "stats")[0])
        self.assertIn("на 20 000 ₽ больше", screen(r, "owner")[0])
        self.assertIn("на 12 000 ₽ меньше", screen(r, "owner")[0])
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
        self.assertIn("место товара в поиске", r["advice"]["actions"]["TOWEL-02"])
        self.assertNotEqual(self.r["advice"]["actions"]["TOWEL-02"], r["advice"]["actions"]["TOWEL-02"])

    def test_no_false_alarms(self):
        r = prepare((DATA / "stable.csv").read_bytes())
        self.assertFalse(r["advice"]["actions"])
        self.assertFalse(shortages(r, 7))
        self.assertIn("Срочных задач нет", screen(r)[0])
        self.assertIn("Без изменений — 2", screen(r, "changes")[0])
        self.assertIn("LAMP-01", screen(r, "unchanged.0")[0])
        self.assertNotIn("LAMP-01", screen(r, "changed.0")[0])

    def test_change_detail_and_status_blocks(self):
        summary = screen(self.r, "manager")[0]
        data = summary.encode("utf-16-le")
        blocks = [data[e["offset"]*2:(e["offset"]+e["length"])*2].decode("utf-16-le")
                  for e in headings(summary) if e["type"] == "blockquote"]
        self.assertEqual(len(blocks), 4)
        self.assertIn("TOWEL-02", blocks[0])
        self.assertIn("BOX-04", blocks[-1])
        self.assertIn("Остаток  10 → 0", screen(self.r, "changed.0")[0])
        self.assertIn("Закончились · 1", screen(self.r, "changes")[0])
        self.assertNotIn("LAMP-01", screen(self.r, "out.0")[0])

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

    def test_plain_language_and_visible_decisions(self):
        for role in ("owner", "manager"):
            text, buttons = screen(self.r, role)
            self.assertLess(len(text), 570)  # Короткая сводка с четырьмя артикулами.
            self.assertNotRegex(text, "ДРР|SKU|атрибуци|По правилам")
            self.assertIn("полтора дня", text)
            self.assertIn("Настольная лампа · LAMP-01", text)
            self.assertIn("Контейнеры для еды · BOX-04", text)
            self.assertIn("Что стоит продвигать?", [title for row in buttons for title, _ in row])
        self.assertIn("Из каждых 100 ₽ выручки на рекламу ушло 12,3 ₽", screen(self.r, "stats")[0])
        self.assertIn("Деньги ещё не потеряны", screen(self.r, "math.5")[0])

    def test_articles_in_list_buttons_and_product_cards(self):
        for view in ("all.0", "all.1", "tasks.0", "ideas.0"):
            text, rows = screen(self.r, view)
            products = [(title, cmd) for row in rows for title, cmd in row if cmd.startswith("item.")]
            self.assertTrue(products, view)
            for title, cmd in products:
                item = self.r["items"][int(cmd.split(".")[1])]
                label = f'{item["name"]} · {item["sku"]}'
                self.assertIn(label, text, view)
                self.assertIn(label, title, view)
                card = screen(self.r, cmd)[0]
                self.assertEqual(card.splitlines()[:2], [item["name"], f'Артикул {item["sku"]}'])
        for view in ("stats", "supply.5", "math.5"):
            self.assertIn("Настольная лампа · LAMP-01", screen(self.r, view)[0], view)

    def test_missing_name_shows_article_once(self):
        r = prepare(b"date,sku,orders,revenue,ads,stock\n"
                    b"2026-10-05,LAMP-01,10,10000,500,11\n"
                    b"2026-10-06,LAMP-01,10,10000,500,1\n")
        for view in ("owner", "manager", "all.0", "tasks.0", "item.0", "supply.5", "math.5"):
            text, rows = screen(r, view)
            self.assertEqual(text.count("LAMP-01"), 1, view)
            for row in rows:
                for title, command in row:
                    if command == "item.0":
                        self.assertEqual(title.count("LAMP-01"), 1, view)

    def test_scenario_follows_navigation(self):
        text, rows = screen(self.r, "supply.9")
        self.assertIn("9 дней", text)
        next_view = next(cmd for row in rows for label, cmd in row if label == "Собственник")
        self.assertIn("ждать поставку 9 дней", screen(self.r, next_view)[0])
        self.assertEqual(self.r["items"][0]["sku"], "TOWEL-02")

    def test_ruble_examples_near_cutoffs(self):
        self.assertIn("чуть больше 15", ad_share({"drr": 15.001, "ads": 100}))
        self.assertIn("посчитать нельзя", ad_share({"drr": None, "ads": 100}))
        self.assertIn("120 ₽", ad_share({"drr": 120, "ads": 120}))

    def test_heading_offsets_include_surrogate_pairs(self):
        text = "Склад 📦\nАртикул <01>\n\nПроверьте расход\nСравните суммы."
        data = text.encode("utf-16-le")
        titles = [data[e["offset"]*2:(e["offset"]+e["length"])*2].decode("utf-16-le")
                  for e in headings(text)]
        self.assertEqual(titles, ["Склад 📦", "Проверьте расход"])
