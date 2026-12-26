"""Проверка выгрузки и расчёты. Внутри выручка и расходы хранятся в копейках."""

import csv
import re
from datetime import date, timedelta
from fractions import Fraction
from io import StringIO
from typing import NamedTuple


class Row(NamedTuple):
    name: str
    orders: int
    revenue: int
    ads: int
    stock: int


REQUIRED = {"date", "sku", "orders", "revenue", "ads", "stock"}
FIELDS = {
    "date": "Дата (date)", "sku": "Артикул (sku)", "name": "Название товара (name)",
    "orders": "Заказы (orders)", "revenue": "Выручка (revenue)",
    "ads": "Расходы на рекламу (ads)", "stock": "Остаток (stock)",
}
INTEGER = r"(?:[0-9]+|[0-9]{1,3}(?:[ \xa0\u202f][0-9]{3})+)"


def _number(raw, field):
    money = field in ("revenue", "ads")
    pattern = INTEGER + (r"(?:[.,][0-9]{1,2})?" if money else "")
    if len(raw) > 24 or not re.fullmatch(pattern, raw):
        tip = ("Введите сумму в рублях без знака ₽, например 0 или 1250.50."
               if money else "Укажите целое число от 0 до 1 000 000.")
        raise ValueError(f"{FIELDS[field]}. {tip}")
    whole, _, decimals = "".join(raw.split()).replace(",", ".").partition(".")
    if money:
        value = int(whole) * 100 + int(decimals.ljust(2, "0"))
        if value > 100_000_000_000:
            raise ValueError(f"{FIELDS[field]}. Проверьте сумму в рублях. Допустимо до 1 млрд ₽.")
        return value
    if int(whole) > 1_000_000:
        raise ValueError(f"{FIELDS[field]}. Укажите целое число от 0 до 1 000 000.")
    return int(whole)


def _read(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1251")
        except UnicodeDecodeError:
            raise ValueError("Сохраните CSV в кодировке UTF-8 или Windows-1251.") from None
    delimiter = ";" if ";" in text.partition("\n")[0] else ","
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    table, skus = {}, set()
    try:
        header = [s.strip().lower() for s in next(reader, [])]
        missing = REQUIRED.difference(header)
        if missing:
            fields = ", ".join(label for key, label in FIELDS.items() if key in missing)
            raise ValueError(f"Добавьте в таблицу обязательные поля — {fields}. Для заголовков используйте названия в скобках.")
        if "" in header or len(header) != len(set(header)):
            raise ValueError("Заполните пустые заголовки и уберите повторы. У каждого столбца должно быть своё название.")
        for values in reader:
            if not values:
                continue
            if len(values) != len(header):
                raise ValueError(f"В строке {len(values)} полей, а в заголовке {len(header)}. "
                                 "Проверьте разделители и пустые ячейки.")
            row = dict(zip(header, (s.strip() for s in values)))
            try:
                day = date.fromisoformat(row["date"])
                if day.isoformat() != row["date"]:
                    raise ValueError
            except ValueError:
                raise ValueError(f"{FIELDS['date']}. Укажите дату в формате ГГГГ-ММ-ДД, например 2026-10-06.") from None
            sku = row["sku"]
            name = (row.get("name") or sku).replace("\xa0", " ").replace("\u202f", " ")
            if not sku or len(sku) > 40 or not sku.isprintable():
                raise ValueError(f"{FIELDS['sku']}. Введите от 1 до 40 символов в одну строку.")
            if len(name) > 80 or not name.isprintable():
                raise ValueError(f"{FIELDS['name']}. Сократите название до 80 символов и уберите переносы строк.")
            products = table.setdefault(day, {})
            if sku in products:
                raise ValueError(f"Артикул {sku} за {day:%d.%m.%Y} встречается повторно. "
                                 "Сверьте записи и оставьте одну строку с итогами за этот день.")
            skus.add(sku)
            if len(skus) > 100 or len(table) > 31:
                raise ValueError("Сократите выгрузку до 100 артикулов за период до 31 дня.")
            numbers = (_number(row[k], k) for k in ("orders", "revenue", "ads", "stock"))
            products[sku] = Row(name, *numbers)
    except csv.Error:
        raise ValueError(f"Строка {max(1, reader.line_num)}. Проверьте кавычки и длину полей CSV.") from None
    except ValueError as error:
        raise ValueError(f"Строка {max(1, reader.line_num)}. {error}") from None

    days = sorted(table)
    if len(days) < 2:
        raise ValueError("Для сравнения добавьте данные хотя бы за два дня подряд.")
    if (days[-1] - days[0]).days != len(days) - 1:
        gap = next(a + timedelta(days=1) for a, b in zip(days, days[1:]) if (b - a).days > 1)
        raise ValueError(f"Нет данных за {gap:%d.%m.%Y}. Добавьте пропущенные дни для всех артикулов.")
    for day in days:
        absent = skus.difference(table[day])
        if absent:
            raise ValueError(f"За {day:%d.%m.%Y} нет строки для артикула {min(absent)}. "
                             "Проверьте артикул или добавьте строку, даже если заказов не было.")
    return table, days


def _item(sku, rows):
    now, prev = rows[-1], rows[-2]
    n = len(rows)
    orders = sum(r.orders for r in rows)
    cents = sum(r.revenue for r in rows)
    avg = Fraction(orders, n)
    baseline = Fraction(orders - now.orders, n - 1)
    change = 100 * (now.orders - baseline) / baseline if baseline else None
    cover = now.stock / avg if avg else None
    flags = []
    if now.stock == 0:
        flags.append("sold_out")
    elif cover is not None and cover < 7:
        flags.append("critical" if cover < 3 else "low")
    if now.ads > 0 and not now.revenue:
        flags.append("ad_waste")
    elif 100 * now.ads > 15 * now.revenue:
        flags.append("high_drr")
    if change is not None and change <= -30:
        flags.append("drop")

    # Отсекаем малую базу, разовую скидку и кандидатов с недостаточным запасом.
    growth = (
        n == 3 and not flags and baseline >= 5 and change >= 20 and cover >= 14
        and all(0 < r.ads * 10 <= r.revenue for r in rows)
        and 100 * now.revenue * (orders - now.orders) >= 95 * (cents - now.revenue) * now.orders
    )
    return {
        "sku": sku, "name": now.name, "orders": now.orders, "prev_orders": prev.orders,
        "baseline": float(baseline), "change": float(change) if change is not None else None,
        "revenue": now.revenue / 100, "prev_revenue": prev.revenue / 100,
        "ads": now.ads / 100, "prev_ads": prev.ads / 100,
        "drr": 100 * now.ads / now.revenue if now.revenue else None,
        "stock": now.stock, "prev_stock": prev.stock,
        "avg": float(avg), "cover": float(cover) if cover is not None else None,
        "price": cents / (100 * orders) if orders else 0,
        "flags": flags, "growth": growth,
        "window_days": n, "window_orders": orders, "window_cents": cents,
    }


def analyze(data: bytes) -> dict:
    """Вернуть показатели последнего дня и динамику по окну до трёх дней."""
    table, days = _read(data)
    today, yesterday = table[days[-1]], table[days[-2]]
    revenue = sum(r.revenue for r in today.values())
    ads = sum(r.ads for r in today.values())
    return {
        "date": days[-1].isoformat(), "days": len(days),
        "orders": sum(r.orders for r in today.values()),
        "prev_orders": sum(r.orders for r in yesterday.values()),
        "revenue": revenue / 100, "ads": ads / 100,
        "prev_revenue": sum(r.revenue for r in yesterday.values()) / 100,
        "drr": 100 * ads / revenue if revenue else None,
        "items": [_item(sku, [table[d][sku] for d in days[-3:]]) for sku in sorted(today)],
    }


def comparisons(report: dict) -> dict:
    """Сравнить два последних дня, сохранив индексы товаров в текущем отчёте."""
    groups = {key: [] for key in ("available", "out", "ran_out", "restocked", "changed", "unchanged", "unknown")}
    fields = ("orders", "revenue", "ads", "stock")
    for index, item in enumerate(report["items"]):
        stock = item["stock"]
        groups["available" if stock > 0 else "out"].append(index)
        previous_stock = item.get("prev_stock")
        if previous_stock is not None:
            if previous_stock > 0 and stock == 0:
                groups["ran_out"].append(index)
            elif previous_stock == 0 and stock > 0:
                groups["restocked"].append(index)

        # В старых отчётах нет вчерашних остатков и расходов на рекламу.
        if any(item.get("prev_" + field) is None for field in fields):
            groups["unknown"].append(index)
        elif any(item[field] != item["prev_" + field] for field in fields):
            groups["changed"].append(index)
        else:
            groups["unchanged"].append(index)
    return groups


def forecast(item: dict, days: int) -> tuple[int, float]:
    """Дефицит в штуках и выручка под риском при прежнем темпе и цене заказа."""
    if type(days) is not int or days < 0:
        raise ValueError("Срок поставки — целое число дней от нуля.")
    n, orders = item["window_days"], item["window_orders"]
    # До самого конца храним дефицит в долях 1/n, иначе на границе добавится лишняя штука.
    shortage = max(0, orders * days - item["stock"] * n)
    if not shortage:
        return 0, 0.0
    units = (shortage + n - 1) // n
    denominator = n * orders
    cents = (shortage * item["window_cents"] + denominator // 2) // denominator
    return units, cents / 100
