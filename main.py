"""python main.py            — разобрать пример без сети
python main.py orders.csv — разобрать свой файл
python main.py --bot      — запустить Telegram
"""
import argparse
import getpass
import json
import os
import sys
import time
from pathlib import Path

from advisor import DEFAULT_MODEL, LOCAL_MODEL
from report import prepare, screen

ROOT = Path(__file__).resolve().parent
LIMIT = 1_000_000


def load_config():
    env = ROOT / ".env"
    if env.is_file():
        for line in env.read_text("utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, sep, value = line.partition("=")
                if sep and key.strip() in {"TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "OPENAI_API_KEY", "OPENAI_MODEL"}:
                    os.environ.setdefault(key.strip(), value.strip())


def save(report, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description="MarketPulse · утренняя сводка")
    parser.add_argument("csv", type=Path, nargs="?", default=ROOT / "data/sales.csv")
    parser.add_argument("--bot", action="store_true", help="принимать файлы в Telegram")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--local", action="store_true", help="запустить локальную Qwen без API-ключа")
    modes.add_argument("--ai", action="store_true", help="разрешить платный запрос к OpenAI")
    parser.add_argument("--chatgpt", action="store_true", help="вопросы по сводке через подписку ChatGPT")
    parser.add_argument("--ask", metavar="ВОПРОС", help="проверить вопрос к CSV через вход ChatGPT")
    args = parser.parse_args()
    if args.ask is not None and (args.bot or args.ai):
        parser.error("--ask запускается без --bot и --ai")
    if args.chatgpt and (not args.bot or args.ai):
        parser.error("Для вопросов используйте --chatgpt --bot без --ai")
    load_config()
    key = ""
    if args.ai:
        key = os.getenv("OPENAI_API_KEY") or getpass.getpass("Ключ OpenAI (Enter — продолжить без AI) ").strip()
    model = LOCAL_MODEL if args.local else DEFAULT_MODEL
    if args.ai:
        model = os.getenv("OPENAI_MODEL") or DEFAULT_MODEL
    if args.local:
        from local_ai import MODEL, PYTHON
        if not (MODEL.is_file() and PYTHON.is_file()):
            raise ValueError("Сначала установите Qwen командой python local_ai.py --setup")
        print("Режим — локальная Qwen. Платный API отключён.")
    if args.bot:
        from telegram_bot import Bot
        token = os.getenv("TELEGRAM_BOT_TOKEN") or getpass.getpass("Токен нового бота от @BotFather ").strip()
        chat = os.getenv("TELEGRAM_CHAT_ID", "")
        if not token or ":" not in token or any(c.isspace() for c in token):
            raise ValueError("Нужен токен Telegram-бота.")
        if chat and not (chat.isascii() and chat.isdigit() and int(chat) > 0):
            raise ValueError("TELEGRAM_CHAT_ID должен быть ID личного чата.")
        Bot(token, int(chat) if chat else None, ROOT, key, model, save, LIMIT, chatgpt_enabled=args.chatgpt).run()
        return
    with args.csv.open("rb") as f:
        data = f.read(LIMIT+1)
    if len(data) > LIMIT:
        raise ValueError("Нужен CSV до 1 МБ.")
    start = time.perf_counter()
    r = prepare(data, key, model)
    if args.ask is not None:
        import chatgpt
        import questions
        question = args.ask.strip()
        if not 1 <= len(question) <= questions.LIMIT:
            parser.error(f"Введите вопрос длиной до {questions.LIMIT} символов.")
        try:
            print(questions.answer(r, question, chatgpt.classify(question)))
        except (chatgpt.Unavailable, questions.Clarify) as exc:
            sys.exit(str(exc))
        return
    ms = (time.perf_counter() - start) * 1000
    save(r, ROOT / "reports/latest.json")
    for view in ("owner", "manager", "supply.5"):
        print(screen(r, view)[0], "\n" + "─" * 48)
    print(f"Анализ за {ms:.1f} мс · reports/latest.json")
    if args.local or args.ai:
        from report import method
        print(method(r))
    if r["advice"]["usage"]:
        print("Токены", r["advice"]["usage"])


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"Проверьте ввод или настройки. {exc}")
    except KeyboardInterrupt:
        print("\nРабота остановлена.")
