"""Доставка по часам, сохранение настроек и выбор источника без сети."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from main import LIMIT, ROOT, save
from telegram_bot import Bot, TelegramError


class MorningTests(unittest.TestCase):
    ten = datetime(2026, 10, 6, 10).astimezone()
    before = ten - timedelta(minutes=1)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(ROOT / "data", self.root / "data")
        self.sent = []
        transport = patch("telegram_bot.urlopen", self.respond)
        transport.start()
        self.addCleanup(transport.stop)
        self.bot = self.restart()
        self.bot.tick(self.before)
        self.assertFalse(self.sent)

    def restart(self):
        return Bot("100:fake", 42, self.root, "", "", save, LIMIT)

    def respond(self, request, timeout):
        if isinstance(request, str):
            return BytesIO((self.root / "data/sales.csv").read_bytes())
        if request.full_url.endswith("/sendMessage"):
            body = json.loads(request.data)
            self.assertEqual(body["chat_id"], 42)
            self.sent.append(body["text"])
        return BytesIO(b'{"ok":true,"result":{"file_path":"shop.csv"}}')

    def handle(self, command, chat=42):
        msg = {"chat": {"type": "private", "id": chat}, "message_id": 25}
        if command == "upload":
            msg["document"] = {"file_name": "shop.csv", "file_id": "file"}
        elif command.startswith("/"):
            msg["text"] = command
        with patch("telegram_bot.datetime") as clock:
            clock.now.return_value = self.before
            if command.startswith(("cfg:", "demo:")):
                self.bot.handle({"callback_query": {"message": msg, "data": command, "id": "q"}})
            else:
                self.bot.handle({"message": msg})

    def test_reminder_only_once_even_after_restart(self):
        self.bot.tick(self.ten)
        self.bot.tick(self.ten)
        self.restart().tick(self.ten + timedelta(minutes=1))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("CSV", self.sent[0])

    def test_preview_and_demo_do_not_consume_or_replace_upload(self):
        self.handle("upload")
        self.handle("cfg:owner")
        self.handle("demo:stable")
        self.sent.clear()
        self.handle("cfg:preview")
        self.restart().tick(self.ten)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("Пробное", self.sent[0])
        self.assertIn("Утренняя", self.sent[1])
        for text in self.sent:
            self.assertIn("Собственник", text)
            self.assertIn("108 000", text)

    def test_old_upload(self):
        self.handle("upload")
        self.sent.clear()
        self.bot.tick(self.ten + timedelta(days=2))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("06.10.2026", self.sent[0])
        self.assertNotIn("TOWEL-02", self.sent[0])

    def test_same_upload_is_not_reported_again_tomorrow(self):
        self.handle("upload")
        self.sent.clear()
        self.bot.tick(self.ten)
        self.restart().tick(self.ten + timedelta(days=1))
        self.assertEqual(len(self.sent), 2)
        self.assertIn("TOWEL-02", self.sent[0])
        self.assertNotIn("TOWEL-02", self.sent[1])

    def test_time_other_chat_and_disable(self):
        self.handle("/time 10:15")
        self.sent.clear()
        self.handle("/time 10:00", chat=43)
        self.handle("cfg:off", chat=43)
        self.bot = self.restart()
        self.bot.tick(self.ten)
        self.assertFalse(self.sent)
        self.bot.tick(self.ten.replace(minute=15))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("CSV", self.sent[0])
        self.handle("cfg:off")
        self.sent.clear()
        self.restart().tick(self.ten.replace(minute=15) + timedelta(days=1))
        self.assertFalse(self.sent)

    @patch("telegram_bot.time.monotonic")
    def test_retry_after_network_failure(self, clock):
        clock.return_value = 100
        with patch("telegram_bot.urlopen", side_effect=TimeoutError), self.assertRaises(TelegramError):
            self.bot.tick(self.ten)
        clock.return_value = 159
        self.bot.tick(self.ten + timedelta(seconds=59))
        self.assertFalse(self.sent)
        clock.return_value = 160
        self.bot.tick(self.ten + timedelta(minutes=1))
        self.assertEqual(len(self.sent), 1)
