"""Разбор личного вопроса через Codex CLI с авторизацией ChatGPT."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

MODEL = "gpt-6-luna"
TOPICS = ["supply", "ads", "growth", "drop", "plan", "sales", "profit", "other"]
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "topic": {"type": "string", "enum": TOPICS},
        "product": {"type": "string"},
        "days": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["topic", "product", "days"],
}
PROMPT = Path(__file__).with_name("prompts") / "question.txt"


class Unavailable(Exception):
    """Сообщение для пользователя. Вывод CLI и детали окружения в чат не попадают."""


def executable():
    name = "codex.exe" if os.name == "nt" else "codex"
    cli = shutil.which(name)
    if not cli and os.name == "nt" and os.getenv("LOCALAPPDATA"):
        # У настольного клиента каталог зависит от версии, он не всегда в PATH.
        folder = Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin"
        cli = max(folder.glob("*/codex.exe"), key=lambda p: p.stat().st_mtime, default=None)
    if not cli:
        raise Unavailable("Не найден Codex CLI. Установите его на компьютере с ботом.")
    return str(Path(cli).resolve())


def _run(args, folder, data="", timeout=8):
    # Дочернему процессу не нужны ключи бота и платного API.
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "LOCALAPPDATA", "APPDATA",
            "TEMP", "TMP", "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "CODEX_HOME",
            "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    result = subprocess.run(args, cwd=folder, env=env, input=data.encode("utf-8"),
                            capture_output=True, timeout=timeout, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.returncode, (result.stdout, result.stderr)


def classify(question):
    """На вход модели идёт вопрос. Файлы магазина и ответ Telegram остаются у Python."""
    try:
        cli = executable()
        with tempfile.TemporaryDirectory(prefix="marketpulse-") as folder:
            code, status = _run([cli, "login", "status"], folder)
            if code or b"logged in using chatgpt" not in b" ".join(status).lower():
                raise Unavailable("Откройте на компьютере codex login и войдите через ChatGPT.")
            schema = Path(folder) / "schema.json"
            schema.write_text(json.dumps(SCHEMA), "utf-8")
            cmd = [cli, "exec", "--ephemeral", "--ignore-user-config", "--sandbox", "read-only",
                   "--skip-git-repo-check", "--no-read-memories", "--no-subagents",
                   "--web-search", "disabled", "-m", MODEL, "--output-schema", str(schema)]
            for feature in ("shell_tool", "apps", "plugins", "browser_use", "computer_use", "hooks", "memories"):
                cmd.extend(["--disable", feature])
            prompt = PROMPT.read_text("utf-8") + "\n" + json.dumps({"question": question}, ensure_ascii=False)
            code, (output, _) = _run([*cmd, "-"], folder, prompt, timeout=30)
            if code or len(output) > 2048:
                raise Unavailable("ChatGPT не ответил. Проверьте подключение и лимит подписки.")
            return json.loads(output.decode("utf-8"))
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise Unavailable("Не удалось получить ответ ChatGPT. Попробуйте ещё раз.") from None
