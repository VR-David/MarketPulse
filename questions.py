"""ChatGPT выбирает тип вопроса. Факты и выводы строятся из сохранённой сводки."""
import re

import chatgpt
from engine import forecast
from report import (ad_share, advice, cash, change_in_orders, day, detail, duration, num,
                    product_label, risk_total, shortages, stats, stock_fact, summary)

EXAMPLES = {
    "week": "Чего не хватит через 7 дней?",
    "ads": "Где проверить рекламу?",
    "plan": "С чего начать утро?",
}
LIMIT = 300


class Clarify(ValueError):
    """Для ответа нужно уточнение, а не новый файл."""


def _norm(s):
    return s.casefold().replace("ё", "е").strip()


def _stem(word):
    # Небольшой каталог. Сначала ищем точный артикул, затем слова с русскими окончаниями.
    short = re.sub(r"(ами|ями|ому|ого|ой|ая|ые|ый|ое|ах|ам|ов|ом|ей|[аеиоуыюя])$", "", word)
    # Беглая гласная родительного падежа, например «кружек» и «кружки».
    short = re.sub(r"(?<=[бвгджзклмнпрстфхцчшщ])[ео]к$", "к", short)
    return short if len(short) >= 3 else word


def _find(items, product):
    for key in ("sku", "name"):
        same = [i for i in items if _norm(i[key]) == product]
        if same:
            return same
    def words(text):
        return {_stem(w) for w in re.findall(r"\w+", _norm(text)) if len(w) > 2}
    wanted = words(product)
    return [i for i in items if wanted and wanted <= words(i["name"])]


def _check(question, result):
    if not isinstance(result, dict) or set(result) != {"topic", "product", "days"}:
        raise Clarify("Не удалось разобрать вопрос. Попробуйте сформулировать его короче.")
    topic, product, days = result["topic"], result["product"], result["days"]
    if topic not in chatgpt.TOPICS or topic == "other":
        raise Clarify("Спросите про один товар или весь магазин. Могу сравнить два срока поставки, "
                      "проверить рекламу, заказы и остатки. Укажите полный срок в днях.")
    if not isinstance(product, str) or len(product) > 100 or _norm(product) not in _norm(question):
        raise Clarify("Уточните товар. Лучше всего указать его артикул из таблицы.")
    if (not isinstance(days, list) or len(days) > 2 or (days and topic != "supply")
            or any(type(d) is not int or not 1 <= d <= 60 for d in days)):
        raise Clarify("Укажите один или два срока поставки в днях от 1 до 60.")
    if topic == "supply":
        # Не принимаем числа от модели, которых не было в вопросе. Цифры SKU не сроки.
        rest = _norm(question).replace(_norm(product), " ") if _norm(product) else _norm(question)
        # При сравнении важны оба срока. Например, ответ [3] на «3 вместо 7»
        # содержал бы правдоподобный расчёт, но потерял бы второй сценарий.
        rest = re.sub(r"\b(?:две|2) недели\b", "14 дней", rest)
        values = {int(s) for s in re.findall(r"(?<![\w-])\d+(?!\w)", rest)}
        for n, word in enumerate(("один|одного|через день", "два|двух", "три|трех", "четыре|четырех",
                                  "пять|пяти", "шесть|шести", "семь|семи|недел[юия]"), 1):
            if re.search(r"\b(?:" + word + r")\b", rest):
                values.add(n)
        if set(days) != values or re.search(r"\d[.,]\d|(?<!\w)-\d", rest):
            raise Clarify("Укажите только товар и срок в днях, например «Хватит ли ламп на 4 дня?»")
    return topic, _norm(product), sorted(set(days))


def _supply(report, item, days):
    if item:
        title = product_label(item)
        if item["cover"] is None:
            return (f'{title}\nНа складе {item["stock"]} шт. В таблице нет заказов на этот товар. '
                    'Нехватку оценить нельзя.')
        if not days:
            return f"{title}\n{stock_fact(item)}"
        lines = [title, f'На складе {item["stock"]} шт. В среднем продаётся {num(item["avg"], 2)} шт. в день.']
        missing = [forecast(item, d)[0] for d in days]
        for d, qty in zip(days, missing):
            status = f"может не хватить {qty} шт." if qty else "запаса хватит."
            lines.append(f"Поставка через {duration(d)} — {status}")
        diff = missing[-1] - missing[0]
        if diff:
            lines.append(f"Если привезти раньше, нехватка сократится на {diff} шт.")
        return "\n\n".join(lines) + "\nПри прежнем темпе продаж, без других поставок."
    if not days:
        raise Clarify("Через сколько дней приедет партия? Например, «Чего не хватит через 4 дня?»")
    blocks = []
    for d in days:
        rows = shortages(report, d)
        lines = [f"Поставка через {duration(d)}"]
        lines += [f"{product_label(i)} — может не хватить {qty} шт." for i, qty, _ in rows[:4]]
        if len(rows) > 4:
            lines.append(f"Ещё товаров с нехваткой — {len(rows) - 4}.")
        if rows:
            lines.append(f"Под риском около {risk_total(rows)} выручки.")
        else:
            lines.append("По товарам с продажами нехватки не ожидается.")
        blocks.append("\n".join(lines))
    note = "Прогноз при прежних продажах и ценах. Товары без заказов в расчёт не входят."
    return "\n\n".join(blocks + [note])


def answer(report, question, result):
    topic, product, days = _check(question, result)
    items, item = report["items"], None
    if product:
        items = _find(items, product)
        if not items:
            raise Clarify("Такого товара не нашёл. Укажите артикул из раздела «Все товары».")
        if len(items) != 1:
            raise Clarify("Нашлось несколько товаров. Повторите вопрос с артикулом, например " +
                          " или ".join(i["sku"] for i in items[:2]) + ".")
        item = items[0]
    if topic == "supply":
        return _supply(report, item, days)
    if topic == "profit":
        return ("Прибыль по этой таблице не посчитать\nНужны себестоимость, комиссии, "
                "доставка и возвраты. В файле указаны только выручка и расходы на рекламу.")
    if topic == "sales" or (item and topic == "plan"):
        return detail(report, report["items"].index(item)) if item else stats(report)
    if topic == "ads":
        title = "Что проверить в рекламе"
        selected = [i for i in items if item or {"high_drr", "ad_waste"}.intersection(i["flags"])]
    elif topic == "growth":
        title = "Кандидаты на тест рекламы"
        selected = [i for i in items if i["growth"]]
    elif topic == "drop":
        title = "Где стало меньше заказов"
        selected = [i for i in items if item or (i["change"] is not None and i["change"] < 0)]
    else:
        title = "С чего начать утро"
        selected = [i for i in items if i["flags"]]
    if not selected:
        return title + "\nПо выбранным товарам нет совпадений за " + day(report) + "."
    blocks = [title]
    for i in selected[:4]:
        fact, tip = summary(i), advice(report, i)
        if topic == "ads":
            fact = f'Расходы — {cash(i["ads"])}. ' + ad_share(i)
            tip = ("Сверьте даты списания и учёта заказов." if "ad_waste" in i["flags"] else
                   "Проверьте расходы по поисковым запросам." if "high_drr" in i["flags"] else "")
        if topic == "drop":
            fact = change_in_orders(i)
            if "sold_out" in i["flags"]:
                fact += " Запас закончился. Причину спада по заказам установить нельзя."
        if topic == "growth":
            fact = f'Заказы выросли на {num(i["change"])}%. ' + stock_fact(i)
        blocks.append(f"{product_label(i)}\n{fact}" + ("\n" + tip if tip else ""))
    if len(selected) > 4:
        blocks.append(f"Показаны первые 4 из {len(selected)}. Подробности — в карточках товаров.")
    return "\n\n".join(blocks)
