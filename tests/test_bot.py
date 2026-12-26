"""Прогоняем обновления Telegram до HTTP-запросов, не обращаясь к сети."""
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

from advisor import LOCAL_MODEL
from main import LIMIT, ROOT, save
from telegram_bot import Bot


class TelegramTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(ROOT / "data", root / "data")
        self.csv = (root / "data/sales.csv").read_bytes()
        self.saved = root / "reports/42.json"
        self.sent = []
        transport = patch("telegram_bot.urlopen", self.respond)
        transport.start()
        self.addCleanup(transport.stop)
        self.bot = Bot("100:fake", None, root, "", "", save, LIMIT)
        self.chat = {"type": "private", "id": 42}
        with redirect_stdout(StringIO()):
            self.bot.handle({"message": {"chat": self.chat, "text": "/start " + self.bot.pin}})

    def respond(self, request, timeout):
        if isinstance(request, str):
            self.assertTrue(request.endswith("/file/bot100:fake/documents/shop.csv"))
            return BytesIO(self.csv)
        self.sent.append(request)
        return BytesIO(b'{"ok":true,"result":{"file_path":"documents/shop.csv","message_id":19}}')

    @property
    def body(self):
        return json.loads(self.sent[-1].data)

    def press(self, command):
        keyboard = self.body["reply_markup"]["inline_keyboard"]
        data = next(b["callback_data"] for row in keyboard for b in row
                    if b["callback_data"].endswith(command))
        update = {"callback_query": {"id": "q", "data": data, "message": {
            "chat": self.chat, "message_id": 25, "text": self.body["text"]}}}
        self.bot.handle(update)
        return update

    def upload(self):
        document = {"file_name": "shop.csv", "file_id": "file"}
        self.bot.handle({"message": {"chat": self.chat, "document": document}})

    def test_local_progress_becomes_report_and_choices_are_reused(self):
        self.bot.model = LOCAL_MODEL

        def local(cases):
            picks = {k: item["options"][0] for k, item in cases.items()}
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(picks)}}]}

        with patch("local_ai.query", side_effect=local) as choose:
            self.upload()
            self.assertIn("Готовлю сводку", json.loads(self.sent[-2].data)["text"])
            self.assertTrue(self.sent[-1].full_url.endswith("/editMessageText"))
            self.assertEqual(self.body["message_id"], 19)
            self.assertIn("5 из 12", self.body["text"])
            self.press(":owner")
            self.press(":stats")
            self.assertIn("Локальный ИИ Qwen", self.body["text"])
            self.bot.handle({"message": {"chat": self.chat, "text": "/last"}})
            choose.assert_called_once()

    def test_invalid_csv_replaces_progress_without_model(self):
        self.bot.model = LOCAL_MODEL
        self.csv = b"wrong,headers"
        with patch("local_ai.query") as choose:
            self.upload()
            choose.assert_not_called()
        self.assertIn("Проверьте таблицу", self.body["text"])
        self.assertEqual(self.body["message_id"], 19)
        self.assertFalse(self.saved.exists())

    def test_pairing_and_sample(self):
        self.assertIsNone(self.bot.pin)
        self.assertEqual(self.body["chat_id"], 42)
        self.bot.handle({"message": {"chat": {"type": "private", "id": 43}, "text": "/last"}})
        self.assertEqual(len(self.sent), 1)
        self.press("sample")
        request = self.sent[-1]
        self.assertTrue(request.full_url.endswith("/sendDocument"))
        self.assertIn(b'filename="sales.csv"', request.data)
        self.assertIn(self.csv, request.data)

    def test_upload_and_switch_views(self):
        self.upload()
        self.assertIn("Менеджер", self.body["text"])
        self.assertIn("Контейнеры для еды", self.body["text"])
        self.assertEqual(self.body["entities"][0]["type"], "bold")
        original = self.saved.read_bytes()
        self.press(":owner")
        self.assertEqual(self.body["message_id"], 25)
        self.assertIn("Собственник", self.body["text"])
        self.assertIn("12 000 ₽ меньше", self.body["text"])
        self.press(":stats")
        self.assertIn("68 000 ₽", self.body["text"])
        self.press(":owner")
        self.press(":math.5")
        self.assertIn("93 333 ₽", self.body["text"])
        self.press(":supply.5")
        self.press(":supply.3")
        self.assertIn("65 000 ₽", self.body["text"])
        self.press(":supply.7")
        self.assertIn("205 000 ₽", self.body["text"])
        self.press(":owner~7")
        self.assertIn("205 000 ₽", self.body["text"])
        self.assertNotIn("135 000 ₽", self.body["text"])
        self.assertEqual(self.saved.read_bytes(), original)

    def test_invalid_upload_and_old_buttons(self):
        self.upload()
        old_button = self.press(":owner")
        original = self.saved.read_bytes()
        self.csv = b"bad header"
        self.upload()
        self.assertIn("CSV", self.body["text"])
        self.assertEqual(self.saved.read_bytes(), original)
        self.press("demo:stable")
        self.assertIn("Срочных задач нет", self.body["text"])
        self.bot.handle(old_button)
        self.assertIn("/last", self.body["text"])
