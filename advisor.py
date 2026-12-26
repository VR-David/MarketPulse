"""Выбор следующего действия. Модель не может изменить цифры или добавить свой текст."""

import json
import subprocess
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

DEFAULT_MODEL = "gpt-6-luna"
LOCAL_MODEL = "Qwen2.5-0.5B-Instruct-Q4_K_M"

# Первый подходящий сигнал задаёт границы выбора. Первый совет работает без ИИ.
OPTIONS = {
    "sold_out": {
        "срок поставки": "Уточните, когда закончился товар и когда будет поставка.",
        "ускорение поставки": "Узнайте, когда товар закончился и можно ли привезти его раньше.",
    },
    "critical": {
        "ускорение поставки": "Узнайте, можно ли привезти товар раньше.",
        "товар в пути": "Уточните, сколько товара уже в пути и когда он прибудет.",
    },
    "ad_waste": {
        "учёт заказов": "Проверьте, все ли заказы попали в отчёт.",
        "сроки учёта": "Сверьте даты списания рекламы и поступления заказов в отчёт.",
    },
    "low": {
        "запас": "Проверьте, хватит ли товара до следующей поставки.",
        "частичная поставка": "Узнайте, можно ли привезти часть партии раньше.",
    },
    "high_drr": {
        "запросы": "Проверьте, по каким запросам реклама приносит мало заказов.",
        "кампании": "Сравните затраты на один заказ по рекламным кампаниям.",
    },
    "drop": {
        "цена": "Проверьте, менялись ли цена и место товара в поиске.",
        "показы": "Проверьте, как изменились показы и переходы на карточку.",
    },
    "growth": {
        "лимит": "Проверьте прибыль с продажи и задайте лимит на тест рекламы.",
        "тест запроса": "Сверьте маржу и протестируйте один поисковый запрос с дневным лимитом.",
    },
}


def _options(item):
    for signal, actions in OPTIONS.items():
        if signal in item["flags"] or (signal == "growth" and item["growth"]):
            return actions
    return {"наблюдение": "Продолжайте наблюдение."}


def default_action(item):
    return next(iter(_options(item).values()))


def _query(batch, key, model):
    cases = {}
    for i, item in enumerate(batch):
        case = {k: item[k] for k in ("flags", "growth", "orders", "change", "cover", "drr", "ads")}
        options = _options(item)
        cases[str(i)] = dict(case, options=list(options if model == LOCAL_MODEL else options.values()))
    if model == LOCAL_MODEL:
        from local_ai import query
        return query(cases)
    prompt = Path(__file__).with_name("prompts").joinpath("advice.txt").read_text("utf-8")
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
    actions = {item["sku"]: default_action(item) for item in items}
    result = {"mode": "rules", "actions": actions, "usage": {}}
    if not items or (not api_key and model != LOCAL_MODEL):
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
            pick = picks[str(i)]
            options = _options(item)
            if model == LOCAL_MODEL and isinstance(pick, str) and pick in options:
                selected[item["sku"]] = options[pick]
            elif model != LOCAL_MODEL and type(pick) is int and pick in range(len(options)):
                selected[item["sku"]] = list(options.values())[pick]
            else:
                raise ValueError("Недопустимое действие.")
        actions.update(selected)
        result["mode"] = "ai"
    except (OSError, HTTPException, subprocess.SubprocessError, ValueError, KeyError,
            TypeError, IndexError, AttributeError, RecursionError):
        result["mode"] = "fallback"
    return result
