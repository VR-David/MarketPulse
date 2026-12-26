"""Один процесс, длинный опрос Bot API и один личный чат. Веб-сервер не нужен."""
import csv
import io
import json
import secrets
import time
from http.client import HTTPException
from urllib.request import Request, urlopen

from report import prepare, screen

MENU = [
    [("Посмотреть пример сводки", "demo:sales")],
    [("Обычный день", "demo:stable"), ("Лампы закончились", "demo:critical")],
    [("Пример ошибки в таблице", "demo:invalid")],
    [("Скачать образец CSV", "sample")],
]
WELCOME = ("Что сегодня проверить в магазине?\n\n"
           "Пришлите таблицу с продажами и остатками в формате CSV до 1 МБ. "
           "Покажу, что скоро закончится и где стоит проверить рекламу.\n\n"
           "Нет таблицы под рукой?\nОткройте пример с 12 товарами. "
           "Последнюю сводку можно вернуть командой /last.")


def headings(text):
    """Telegram считает индексы в UTF-16. Названия из файла остаются обычным текстом."""
    offset, result = 0, []
    for block in text.split("\n\n"):
        first, newline, _ = block.partition("\n")
        if first and (offset == 0 or newline):
            result.append({"type": "bold", "offset": offset, "length": len(first.encode("utf-16-le")) // 2})
        offset += len(block.encode("utf-16-le")) // 2 + 2
    return result


class TelegramError(Exception):
    pass


class Bot:
    def __init__(self, token, chat, root, key, model, save, limit):
        self.base = "https://api.telegram.org/bot" + token + "/"
        self.chat, self.root, self.key, self.model = chat, root, key, model
        self.save, self.limit = save, limit
        self.pin = secrets.token_hex(6) if not chat else None

    def call(self, method, **body):
        req = Request(self.base + method, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return self.request(req)

    @staticmethod
    def request(req):
        try:
            with urlopen(req, timeout=40) as response:
                return json.load(response)["result"]
        except (OSError, HTTPException, ValueError, KeyError) as e:
            # В URL есть токен, поэтому не выводим адрес или содержимое запроса.
            raise TelegramError(getattr(e, "code", "сеть")) from None

    def send(self, text, buttons=None, edit=None):
        body = {"chat_id": self.chat, "text": text, "entities": headings(text),
                "link_preview_options": {"is_disabled": True}}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [
                [{"text": title, "callback_data": value} for title, value in row] for row in buttons
            ]}
        if edit is not None:
            return self.call("editMessageText", message_id=edit, **body)
        return self.call("sendMessage", **body)

    def download(self, doc):
        if not doc.get("file_name", "").lower().endswith(".csv"):
            raise ValueError("Пришлите файл .csv. Образец доступен по /start.")
        if doc.get("file_size", 0) > self.limit:
            raise ValueError("Файл больше 1 МБ. Оставьте только последние дни.")
        path = self.call("getFile", file_id=doc["file_id"])["file_path"]
        try:
            with urlopen(self.base.replace("/bot", "/file/bot", 1) + path, timeout=20) as f:
                return f.read(self.limit + 1)
        except (OSError, HTTPException):
            raise TelegramError("скачивание") from None

    def sample(self):
        # sendDocument принимает локальные файлы только как multipart/form-data.
        boundary = secrets.token_hex(12)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'
                f'{self.chat}\r\n--{boundary}\r\nContent-Disposition: form-data; '
                'name="document"; filename="sales.csv"\r\nContent-Type: text/csv\r\n\r\n').encode()
        body += (self.root / "data/sales.csv").read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        self.request(Request(self.base+"sendDocument", body,
                             {"Content-Type": "multipart/form-data; boundary="+boundary}))

    def demo(self, scenario):
        file = "stable.csv" if scenario == "stable" else "sales.csv"
        data = (self.root / "data" / file).read_bytes()
        if scenario not in ("critical", "invalid"):
            return data
        rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
        if scenario == "invalid":
            rows.append(rows[-1])
        else:
            lamp = next(r for r in reversed(rows) if r["sku"] == "LAMP-01")
            lamp["stock"] = "0"
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        return stream.getvalue().encode()

    def display(self, report, view, edit=None):
        text, rows = screen(report, view)
        rows = [[(label, report["id"] + ":" + command) for label, command in row] for row in rows]
        self.send(text, rows, edit)

    def handle(self, update):
        cb = update.get("callback_query", {})
        msg = cb.get("message") or update.get("message") or {}
        chat = msg.get("chat", {})
        if chat.get("type") != "private":
            return
        text = msg.get("text", "").strip()
        if self.pin and text == "/start " + self.pin:
            self.chat, self.pin = chat["id"], None
            print(f"Личный чат подключён. Для следующих запусков TELEGRAM_CHAT_ID={self.chat}")
            text = "/start"
        if chat["id"] != self.chat:
            if not self.chat and text == "/start":
                self.call("sendMessage", chat_id=chat["id"], text="Отправьте команду подключения из консоли.")
            return
        dest = self.root / "reports" / f"{self.chat}.json"
        command = cb.get("data", "")
        if cb:
            self.call("answerCallbackQuery", callback_query_id=cb["id"])
        try:
            if command == "sample":
                return self.sample()
            if "document" in msg and not cb:
                data = self.download(msg["document"])
            elif command.startswith("demo:"):
                data = self.demo(command[5:])
            elif command or text == "/last" or text.startswith("/supply"):
                if not dest.exists():
                    return self.send("Сначала загрузите CSV или выберите пример.", MENU)
                report = json.loads(dest.read_text("utf-8"))
                if command:
                    rid, _, view = command.partition(":")
                    if rid != report["id"]:
                        return self.send("Это предыдущий разбор. Открыть актуальный — /last.")
                    if screen(report, view)[0] == text:
                        return
                    return self.display(report, view, msg["message_id"])
                view = "manager"
                if text.startswith("/supply"):
                    parts = text.split()
                    if len(parts) != 2 or not parts[1].isdecimal() or not 1 <= int(parts[1]) <= 60:
                        return self.send("Укажите срок от 1 до 60 дней, например /supply 9.")
                    view = f"supply.{int(parts[1])}"
                return self.display(report, view)
            else:
                return self.send(WELCOME, MENU)
            if len(data) > self.limit:
                raise ValueError("Файл больше 1 МБ.")
            report = prepare(data, self.key, self.model)
            self.save(report, dest)
            self.display(report, "manager")
        except ValueError as exc:
            self.send(f"Проверьте таблицу\n{exc}\n\nИсправьте CSV и отправьте файл ещё раз.", MENU)
        except OSError:
            self.send("Проверьте доступ к файлам проекта и папке reports.")

    def run(self):
        try:
            name = self.call("getMe")["username"]
        except TelegramError as e:
            raise ValueError(f"Telegram недоступен ({e}). Проверьте сеть и токен.") from None
        print(f"Откройте https://t.me/{name} · для выхода Ctrl+C")
        if self.pin:
            print("Отправьте боту эту команду в личном чате\n/start " + self.pin)
        offset = 0
        while True:
            try:
                updates = self.call("getUpdates", offset=offset, timeout=25,
                                    allowed_updates=["message", "callback_query"])
                for update in updates:
                    offset = update["update_id"] + 1
                    self.handle(update)
            except TelegramError as exc:
                if str(exc) in ("401", "409"):
                    raise ValueError("Проверьте токен и убедитесь, что бот не запущен дважды.") from None
                print(f"Ошибка Telegram ({exc}). Повтор опроса через 3 с.")
                time.sleep(3)
