"""Один процесс, длинный опрос Bot API и один личный чат. Веб-сервер не нужен."""
import csv
import io
import json
import secrets
import time
from datetime import datetime, timedelta, date
from hashlib import sha256
from http.client import HTTPException
from urllib.request import Request, urlopen

from advisor import LOCAL_MODEL
from engine import comparisons
from report import prepare, screen
from schedule import defaults, due, configure, mark_sent, parse_time

SETTINGS = ("Настройки", "cfg:open")

MENU = [
    [("Посмотреть пример сводки", "demo:sales")],
    [("Обычный день", "demo:stable"), ("Лампы закончились", "demo:critical")],
    [("Пример ошибки в таблице", "demo:invalid")],
    [("Скачать образец CSV", "sample"), SETTINGS],
]
WELCOME = ("Что сегодня проверить в магазине?\n\n"
           "Пришлите таблицу с продажами и остатками в формате CSV до 1 МБ. "
           "Покажу, что скоро закончится и где стоит проверить рекламу.\n\n"
           "Нет таблицы под рукой?\nОткройте пример с 12 товарами. "
           "Последнюю сводку можно вернуть командой /last.\n\n"
           "Время уведомлений меняется в /settings.")


def headings(text):
    """Telegram считает индексы в UTF-16. Названия из файла остаются обычным текстом."""
    offset, result = 0, []
    def length(s):
        return len(s.encode("utf-16-le")) // 2

    for block in text.split("\n\n"):
        first, newline, _ = block.partition("\n")
        # У задач свой фон и полоса слева. Статус также дан словами.
        if first.startswith(("🔴 ", "🟠 ", "🟡 ", "🟢 ", "Если ждать поставку ")):
            result.append({"type": "blockquote", "offset": offset, "length": length(block)})
        if first and (offset == 0 or newline):
            title = first.split(" · ", 1)[0] if first.startswith(("🔴 ", "🟠 ", "🟡 ", "🟢 ")) else first
            result.append({"type": "bold", "offset": offset, "length": length(title)})
        offset += length(block) + 2
    return result


def settings_screen(cfg, now, choose=False):
    zone = now.strftime("%z")
    offset = f"UTC{zone[:3]}:{zone[3:]}" if zone else "местное время"
    if choose:
        return (f"Во сколько присылать сводку?\nВремя компьютера · {offset}\n\n"
                "Выберите время ниже. Для своего времени отправьте команду /time 09:30.",
                [[(s, "cfg:" + s) for s in ("08:00", "09:00", "10:00")],
                 [(s, "cfg:" + s) for s in ("11:00", "12:00", "13:00")],
                 [("К настройкам", "cfg:open")]])
    enabled, manager = cfg["enabled"], cfg["role"] == "manager"
    status = "Включено" if enabled else "Выключено"
    role = "Задачи менеджера" if manager else "Итоги для собственника"
    note = ("Если свежей таблицы нет, напомню её прислать.\n"
            "Оставьте бота запущенным и компьютер включённым." if enabled else
            "Автоматические сообщения отключены. Таблицу можно прислать в любое время.")
    text = (f'Утренняя сводка · {status}\nВремя — {cfg["time"]} · {offset}\n{role}\n\n' + note)
    rows = [[("Изменить время", "cfg:time"), ("Отключить", "cfg:off") if enabled else ("Включить", "cfg:on")],
            [("Получать итоги для собственника", "cfg:owner") if manager else
             ("Получать задачи менеджера", "cfg:manager")],
            [("Проверить сейчас", "cfg:preview")], [("К сводке", "cfg:back")]]
    return text, rows


class TelegramError(Exception):
    pass


class Bot:
    def __init__(self, token, chat, root, key, model, save, limit):
        self.base = "https://api.telegram.org/bot" + token + "/"
        self.chat, self.root, self.key, self.model = chat, root, key, model
        self.save, self.limit = save, limit
        self.pin = secrets.token_hex(6) if not chat else None
        self.settings = None
        self.retry_after = 0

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

    def path(self, folder=""):
        return self.root / "reports" / folder / f"{self.chat}.json"

    def config(self, now):
        if self.settings is None:
            path = self.path("settings")
            if path.exists():
                self.settings = json.loads(path.read_text("utf-8"))
            else:
                self.store_config(defaults(now))
        return self.settings

    def store_config(self, value):
        self.save(value, self.path("settings"))
        self.settings = value

    def preferences(self, action, now, edit=None, current_text=""):
        cfg = self.config(now)
        if action == "preview":
            return self.morning(now, preview=True)
        if action == "back":
            if not self.path().exists():
                return self.send(WELCOME, MENU, edit)
            report = json.loads(self.path().read_text("utf-8"))
            return self.display(report, cfg["role"], edit)
        if action not in ("open", "time"):
            try:
                if action in ("on", "off"):
                    cfg = configure(cfg, now, enabled=action == "on")
                elif action in ("manager", "owner"):
                    cfg = configure(cfg, now, role=action)
                else:
                    cfg = configure(cfg, now, at=action)
            except ValueError as exc:
                return self.send(str(exc) + " Например, /time 09:30.", [[SETTINGS]])
            self.store_config(cfg)
        text, rows = settings_screen(cfg, now, action == "time")
        if text != current_text:
            self.send(text, rows, edit)

    def morning(self, now, preview=False):
        """Примеры не подменяют загруженный пользователем CSV."""
        cfg = self.config(now)
        path = self.path("uploads")
        report = json.loads(path.read_text("utf-8")) if path.exists() else None
        title = "Пробное уведомление" if preview else "Утренняя сводка"
        if report is None:
            text = f"{title}\n\nСвежей таблицы нет. Пришлите CSV за последние дни — я сравню продажи и остатки."
            self.send(text, [[("Посмотреть учебный пример", "demo:sales")],
                             [("Скачать образец CSV", "sample")], [SETTINGS]])
            return None
        date_of_data = date.fromisoformat(report["date"])
        fresh = now.date() - timedelta(days=1) <= date_of_data <= now.date()
        if not fresh or cfg.get("last_data") == report["version"]:
            text = (f'{title}\n\nСвежих данных нет\nПоследний отчёт за {date_of_data:%d.%m.%Y}. '
                    "Пришлите новую таблицу, чтобы проверить, что изменилось.")
            if date_of_data > now.date():
                text = f'{title}\n\nВ таблице будущая дата {date_of_data:%d.%m.%Y}. Проверьте её и пришлите CSV заново.'
            self.send(text, [[("Открыть прошлый отчёт", "u" + report["id"] + ":" + cfg["role"])], [SETTINGS]])
            return None
        groups = comparisons(report)
        delta = (f'Изменились — {len(groups["changed"])}   ·   Без изменений — {len(groups["unchanged"])}'
                 if not groups["unknown"] else "Чтобы сравнить дни, обновите таблицу.")
        self.display(report, cfg["role"], upload=True, prefix=title + "\n" + delta + "\n\n")
        return report["version"]

    def tick(self, now):
        if not self.chat or not due(self.config(now), now) or time.monotonic() < self.retry_after:
            return
        self.retry_after = time.monotonic() + 60
        version = self.morning(now)
        # Сетевой сбой выше не отмечает день как отправленный.
        sent = mark_sent(self.settings, now)
        if version:
            sent["last_data"] = version
        self.settings = sent
        self.store_config(sent)
        self.retry_after = 0

    def display(self, report, view, edit=None, *, upload=False, prefix=""):
        text, rows = screen(report, view)
        key = ("u" if upload else "") + report["id"] + ":"
        rows = [[(label, key + command) for label, command in row] for row in rows]
        if view.split("~")[0] in ("owner", "manager"):
            rows[-2].append(SETTINGS)
        self.send(prefix + text, rows, edit)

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
        command = cb.get("data", "")
        if cb:
            self.call("answerCallbackQuery", callback_query_id=cb["id"])
        progress_id = None
        try:
            if command.startswith("cfg:") or (not cb and text.split(" ", 1)[0] in ("/settings", "/time")):
                action = command[4:] if cb else "open"
                if not cb and text.startswith("/time"):
                    try:
                        action = parse_time(text.partition(" ")[2])
                    except ValueError:
                        return self.send("Укажите часы и минуты, например /time 09:30.", [[SETTINGS]])
                return self.preferences(action, datetime.now().astimezone(), msg.get("message_id") if cb else None, text)
            upload = command.startswith("u") and ":" in command
            dest = self.path("uploads" if upload else "")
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
                    rid, _, view = command.removeprefix("u").partition(":")
                    if rid != report["id"]:
                        return self.send("Это предыдущий разбор. Открыть актуальный — /last.")
                    if screen(report, view)[0] == text:
                        return
                    return self.display(report, view, msg["message_id"], upload=upload)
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
            if self.model == LOCAL_MODEL:
                # Сводка заменит это сообщение, а не добавит ещё одно в чат.
                status = self.send("Готовлю сводку…\nПроверяю заказы, рекламу и остатки.")
                progress_id = status.get("message_id")
            report = prepare(data, self.key, self.model)
            if not cb:
                report["version"] = sha256(json.dumps(report["items"], sort_keys=True).encode()
                                           + report["date"].encode()).hexdigest()
                self.save(report, self.path("uploads"))
            self.save(report, dest)
            self.display(report, "manager", edit=progress_id)
        except ValueError as exc:
            self.send(f"Проверьте таблицу\n{exc}\n\nИсправьте CSV и отправьте файл ещё раз.", MENU, progress_id)
        except OSError:
            self.send("Проверьте доступ к файлам проекта и папке reports.", edit=progress_id)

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
                now = datetime.now().astimezone()
                try:
                    self.tick(now)
                except (OSError, ValueError, KeyError):
                    print("Не удалось прочитать или сохранить расписание. Проверьте папку reports.")
                updates = self.call("getUpdates", offset=offset, timeout=min(25, 60 - now.second),
                                    allowed_updates=["message", "callback_query"])
                for update in updates:
                    offset = update["update_id"] + 1
                    self.handle(update)
            except TelegramError as exc:
                if str(exc) in ("401", "409"):
                    raise ValueError("Проверьте токен и убедитесь, что бот не запущен дважды.") from None
                print(f"Ошибка Telegram ({exc}). Повтор опроса через 3 с.")
                time.sleep(3)
