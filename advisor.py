"""Выбор следующего действия. Модель не может изменить цифры или добавить свой текст."""

import json
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

DEFAULT_MODEL = "gpt-6-luna"

# Порядок сигналов задаёт приоритет. Первый вариант работает и без сети.
OPTIONS = {
    "sold_out": (
        "Уточните, когда закончился товар и когда придёт поставка.",
        "Сверьте время обнуления остатка и запросите ускоренную поставку.",
    ),
    "critical": (
        "Свяжитесь с поставщиком и уточните, можно ли ускорить отгрузку.",
        "Уточните объём товара в пути и дату приёмки на складе.",
    ),
    "ad_waste": (
        "Сверьте списания с заказами с учётом задержки атрибуции.",
        "Проверьте, на какую карточку ведёт реклама и как учитываются заказы.",
    ),
    "low": (
        "Сверьте дату поставки с оставшимся запасом.",
        "Проверьте, можно ли перенести часть поставки на более раннюю дату.",
    ),
    "high_drr": (
        "Сверьте ставки и расходы по запросам с допустимой ДРР товара.",
        "Проверьте, какие кампании дают клики без заказов.",
    ),
    "drop": (
        "Проверьте, менялись ли цена и видимость карточки в поиске.",
        "Сравните показы и конверсию карточки до и после спада.",
    ),
    "growth": (
        "После проверки маржи протестируйте продвижение с лимитом расходов.",
        "Проверьте маржу и протестируйте новую аудиторию с лимитом расходов.",
    ),
}


def _options(item):
    for signal, actions in OPTIONS.items():
        if signal in item["flags"] or (signal == "growth" and item["growth"]):
            return actions
    return ("Продолжайте наблюдение.",)


def _query(batch, key, model):
    prompt = Path(__file__).with_name("prompts").joinpath("advice.txt").read_text("utf-8")
    cases = {}
    for i, item in enumerate(batch):
        case = {k: item[k] for k in ("flags", "growth", "orders", "change", "cover", "drr", "ads")}
        cases[str(i)] = dict(case, options=_options(item))
    payload = {
        "model": model, "store": False,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(cases, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "actions", "strict": True,
            "schema": {"type": "object", "additionalProperties": False,
                       "properties": {k: {"type": "integer", "enum": list(range(len(c["options"])))}
                                      for k, c in cases.items()},
                       "required": list(cases)},
        }},
        "max_completion_tokens": 400,
    }
    if model == DEFAULT_MODEL:
        payload["reasoning_effort"] = "none"
    request = Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def _unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Повтор индекса товара.")
    return dict(pairs)


def advise(items: list[dict], api_key: str = "", model: str = DEFAULT_MODEL) -> dict:
    """Сначала подготовить весь отчёт локально. При ошибке сохранить эти рекомендации."""
    actions = {item["sku"]: _options(item)[0] for item in items}
    result = {"mode": "rules", "actions": actions, "usage": {}}
    if not api_key or not items:
        return result
    batch = items[:15]
    try:
        response = _query(batch, api_key, model)
        usage = response.get("usage") or {}
        result["usage"] = {k: usage[k] for k in ("prompt_tokens", "completion_tokens")
                           if type(usage.get(k)) is int and usage[k] >= 0}
        choice = response["choices"][0]
        if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
            raise ValueError("Модель не завершила ответ.")
        picks = json.loads(choice["message"]["content"], object_pairs_hook=_unique_keys)
        if not isinstance(picks, dict) or set(picks) != {str(i) for i in range(len(batch))}:
            raise ValueError("Изменился состав товаров.")
        selected = {}
        for i, item in enumerate(batch):
            index = picks[str(i)]
            options = _options(item)
            if type(index) is not int or index not in range(len(options)):
                raise ValueError("Недопустимое действие.")
            selected[item["sku"]] = options[index]
        actions.update(selected)
        result["mode"] = "ai"
    except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        result["mode"] = "fallback"
    return result
