"""Вопросы к таблице и диалог с ботом. Модель и сеть в тестах не требуются."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import chatgpt
from main import ROOT, LIMIT, save
from questions import answer, Clarify
from report import prepare
from telegram_bot import Bot


def intent(topic, product="", *days):
    return {"topic": topic, "product": product, "days": list(days)}


class Questions(unittest.TestCase):
    def setUp(self):
        self.r = prepare((ROOT / "data/sales.csv").read_bytes())

    def test_compare_deliveries(self):
        before = deepcopy(self.r)
        s = answer(self.r, "Если лампы привезут через 3 дня вместо 7?", intent("supply", "лампы", 7, 3))
        for fact in ("LAMP-01", "3 дня — может не хватить 40 шт.", "147 шт.", "на 107 шт."):
            self.assertIn(fact, s)
        self.assertNotIn("TOWEL", s)
        self.assertEqual(self.r, before)

    def test_sku_digits_are_not_days(self):
        s = answer(self.r, "Хватит ли LAMP-01 на неделю?", intent("supply", "LAMP-01", 7))
        self.assertIn("147 шт.", s)
        with self.assertRaises(Clarify):
            answer(self.r, "Хватит ли LAMP-01?", intent("supply", "LAMP-01", 1))

    def test_compare_requires_both_dates(self):
        question = "А если лампы приедут через 3 дня вместо 7?"
        for days in ((3,), (7,), (3, 5), (3, 3)):
            with self.subTest(days=days), self.assertRaises(Clarify):
                answer(self.r, question, intent("supply", "лампы", *days))
        question = "Хватит ли ламп на две недели?"
        self.assertIn("14 дней", answer(self.r, question, intent("supply", "ламп", 14)))
        with self.assertRaises(Clarify):
            answer(self.r, question, intent("supply", "ламп", 7))

    def test_catalog_forms(self):
        s = answer(self.r, "Почему просели кружки?", intent("drop", "кружки"))
        self.assertIn("MUG-03", s)
        self.assertIn("10 заказов", s)
        self.assertIn("4 шт. в день", answer(
            self.r, "Хватит ли ваз на 3 дня?", intent("supply", "ваз", 3)))

    def test_no_sales_in_whole_window(self):
        empty = prepare(b"date,sku,orders,revenue,ads,stock\n"
                        b"2026-10-05,NONE,0,0,0,3\n2026-10-06,NONE,0,0,0,3")
        self.assertIn("нехватку оценить нельзя", answer(
            empty, "Хватит ли NONE на 3 дня?", intent("supply", "NONE", 3)).lower())

    def test_ambiguous_and_unknown(self):
        self.r["items"].append(dict(self.r["items"][1], sku="LAMP-22", name="Чёрная лампа"))
        with self.assertRaisesRegex(Clarify, "несколько"):
            answer(self.r, "Сколько ламп?", intent("sales", "ламп"))
        with self.assertRaisesRegex(Clarify, "не нашёл"):
            answer(self.r, "Есть ли ZZZ-22?", intent("sales", "ZZZ-22"))

    def test_never_print_unverified_model_text(self):
        for result in (None, {}, {"free_text": "1000 ₽"}, intent("profit", "lamp"),
                       intent("other"), intent("sales", "", 4), intent("supply", "", True),
                       intent("supply", "", 0), intent("supply", "", 61), intent("supply", "", 5),
                       intent("supply", "", 4, 4, 4), intent("supply", "Коврик", 4)):
            with self.subTest(result=result), self.assertRaises(Clarify):
                answer(self.r, "Хватит на 4 дня?", result)

    def test_each_topic(self):
        for topic, sku in (("ads", "VASE-05"), ("growth", "BOX-04"), ("plan", "TOWEL-02"),
                           ("sales", "108 000 ₽"), ("profit", "себестоимость")):
            self.assertIn(sku, answer(self.r, "Вопрос", intent(topic)))
        s = answer(self.r, "Поставка через 7 дней", intent("supply", "", 7))
        self.assertIn("205 000 ₽", s)
        self.assertIn("TOWEL-02", s)

    @patch("chatgpt.executable", return_value="codex")
    def test_chatgpt_only(self, _):
        with patch("chatgpt._run", return_value=(0, (b"Logged in using an API key", b""))) as run:
            with self.assertRaises(chatgpt.Unavailable):
                chatgpt.classify("Где проверить рекламу?")
            run.assert_called_once()

    @patch.dict(os.environ, {"OPENAI_API_KEY": "not-used", "TELEGRAM_BOT_TOKEN": "private",
                             "CODEX_API_KEY": "not-used"})
    @patch("chatgpt.executable", return_value="codex")
    def test_no_keys_or_data_in_subprocess(self, _):
        def run(cmd, **kwargs):
            self.assertFalse({"OPENAI_API_KEY", "CODEX_API_KEY", "TELEGRAM_BOT_TOKEN"} & kwargs["env"].keys())
            self.assertNotEqual(ROOT, Path(kwargs["cwd"]))
            if cmd[1] == "login":
                return subprocess.CompletedProcess(cmd, 0, b"", b"Logged in using ChatGPT")
            self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")
            self.assertIn("--no-subagents", cmd)
            self.assertIn("shell_tool", cmd)
            self.assertNotIn("Где реклама?", cmd)
            self.assertIn("Где реклама?", kwargs["input"].decode())
            self.assertNotIn(b"TOWEL-02", kwargs["input"])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(intent("ads")).encode(), b"")
        with patch("subprocess.run", side_effect=run):
            self.assertEqual(intent("ads"), chatgpt.classify("Где реклама?"))


class Dialog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bot = Bot("100:fake", 12, Path(tmp.name), "", "", save, LIMIT, chatgpt_enabled=True)
        self.r = prepare((ROOT / "data/sales.csv").read_bytes())
        save(self.r, self.bot.path())
        self.out = []
        self.bot.call = lambda method, **body: self.out.append(body) or {"message_id": 45}
        model = patch("chatgpt.classify", return_value=intent("ads"))
        self.model = model.start()
        self.addCleanup(model.stop)

    def send(self, text="", command=None, user=12):
        msg = {"chat": {"type": "private", "id": user}, "message_id": 44, "text": text}
        self.bot.handle({"message": msg} if command is None else
                        {"callback_query": {"id": "test", "message": msg, "data": command}})
        return self.out[-1].get("text") if self.out else None

    def test_chat_and_explicit_consent(self):
        self.send("/last")
        self.assertIn("Спросить ChatGPT", str(self.out[-1]))
        self.send("обычное сообщение")
        self.send(command=self.r["id"] + ":ask")
        self.send("чужой вопрос", user=13)
        self.model.assert_not_called()
        self.assertIn("MAT-06", self.send("Где проверить рекламу?"))
        self.assertEqual(self.out[-1]["message_id"], 45)
        self.send("ещё одно сообщение")
        self.model.assert_called_once_with("Где проверить рекламу?")

    def test_cancel_stale_and_limits(self):
        self.send(command=self.r["id"] + ":ask")
        self.send("/last")
        self.send("случайный текст")
        self.assertIn("обновилась", self.send(command="old:ask.week"))
        self.assertIn("300", self.send("/ask " + "x" * 301))
        self.send("/settings")
        self.send("после отмены")
        self.model.assert_not_called()

    def test_demo_cannot_replace_morning_context(self):
        uploaded = prepare((ROOT / "data/stable.csv").read_bytes())
        save(uploaded, self.bot.path("uploads"))
        self.send(command="u" + uploaded["id"] + ":ask")
        self.assertIn("нет совпадений", self.send("Реклама?"))
        self.assertIn("MAT-06", self.send("/ask Реклама?"))

    def test_unavailable_keeps_report(self):
        original = self.bot.path().read_bytes()
        self.model.side_effect = chatgpt.Unavailable("Ошибка входа")
        self.assertIn("Сводка и карточки работают", self.send("/ask Реклама?"))
        self.assertIn("5 из 12", self.send("/last"))
        self.assertEqual(self.bot.path().read_bytes(), original)

    def test_disabled(self):
        self.bot.chatgpt_enabled = False
        self.send("/last")
        self.assertNotIn("Спросить ChatGPT", str(self.out[-1]))
        self.assertIn("выключены", self.send("/ask Реклама?"))
        self.model.assert_not_called()

    def test_unreadable_report_is_local_error(self):
        self.bot.path().write_text("{", "utf-8")
        self.assertIn("Загрузите CSV", self.send("/ask Какие товары проверить?"))
        self.model.assert_not_called()
