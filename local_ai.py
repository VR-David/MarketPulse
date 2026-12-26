"""Локальная Qwen. Установка по запросу, при анализе сеть не используется."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".venv-ai"
PYTHON = RUNTIME / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODEL = RUNTIME / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
URL = ("https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/"
       "9217f5db79a29953eb74d5343926648285ec7e67/" + MODEL.name)
SHA256 = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"


def setup():
    if not PYTHON.is_file():
        print("Создаю отдельное окружение для ИИ…", flush=True)
        subprocess.run([sys.executable, "-m", "venv", RUNTIME], check=True)
    if subprocess.run([PYTHON, "-I", "-c", "import llama_cpp"], stderr=subprocess.DEVNULL).returncode:
        subprocess.run([PYTHON, "-I", "-m", "pip", "install", "--only-binary=:all:",
                        "--extra-index-url", "https://abetlen.github.io/llama-cpp-python/whl/cpu",
                        "llama-cpp-python==0.3.19"], check=True)
    if not MODEL.is_file() or MODEL.stat().st_size != 491_400_032:
        print("Загружаю Qwen с Hugging Face (491 МБ)…", flush=True)
        part = MODEL.with_suffix(".part")
        digest = hashlib.sha256()
        with urlopen(URL, timeout=60) as source, part.open("wb") as target:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
                print(f"\rПолучено {target.tell() // 1_000_000} МБ", end="", flush=True)
        print()
        if digest.hexdigest() != SHA256:
            raise ValueError("Получен неполный или неверный файл модели.")
        part.replace(MODEL)
    print("Локальная модель готова.")


def query(cases):
    # Отдельный процесс освобождает память после расчёта. Тайм-аут не останавливает бота.
    private = {"TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "OPENAI_API_KEY"}
    result = subprocess.run(
        [PYTHON, "-I", __file__, "--infer"], input=json.dumps(cases).encode(),
        env={k: v for k, v in os.environ.items() if k not in private},
        capture_output=True, timeout=30, check=True,
    )
    return json.loads(result.stdout)


def messages(cases):
    prompt = (ROOT / "prompts/local.txt").read_text("utf-8")
    rows = []
    for key, case in cases.items():
        change = "" if case["change"] is None else f' ({case["change"]:+.1f}%)'
        cover = "нет данных" if case["cover"] is None else f'{case["cover"]:.1f} дн.'
        if "sold_out" in case["flags"]:
            cover = "нет на складе"
        ad = f'{case["ads"]:g} руб. без выручки' if case["drr"] is None else f'{case["drr"]:.1f}%'
        rows.append(f'{key}. Заказы {case["orders"]}{change}, запас {cover}, реклама {ad}.')
    return [{"role": "system", "content": prompt}, {"role": "user", "content": "\n".join(rows)}]


def grammar_for(cases):
    # Строка JSON внутри строкового литерала грамматики llama.cpp.
    def literal(text):
        return json.dumps(json.dumps(text, ensure_ascii=False), ensure_ascii=False)

    fields = []
    for key, case in cases.items():
        choices = " | ".join(literal(value) for value in case["options"])
        fields.append(f'{literal(key)} ":" ({choices})')
    return 'root ::= "{" ' + ' "," '.join(fields) + ' "}"'


def infer(cases):
    from llama_cpp import Llama, LlamaGrammar

    model = Llama(model_path=str(MODEL), chat_format="chatml", n_ctx=3072,
                  n_threads=4, n_threads_batch=4, n_batch=384, seed=1, verbose=False)
    return model.create_chat_completion(messages=messages(cases), max_tokens=384,
                                        temperature=0, repeat_penalty=1,
                                        grammar=LlamaGrammar.from_string(grammar_for(cases), verbose=False))


if __name__ == "__main__":
    if sys.argv[1:] == ["--infer"]:
        print(json.dumps(infer(json.load(sys.stdin.buffer))))
    elif sys.argv[1:] == ["--setup"]:
        try:
            setup()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            sys.exit(f"Проверьте доступ к сети и установку Python. {exc}")
    else:
        sys.exit("Установка локальной модели — python local_ai.py --setup")
