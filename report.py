"""Один набор фактов для обоих читателей. Кнопки только меняют представление."""
from datetime import date
from secrets import token_hex

from advisor import DEFAULT_MODEL, LOCAL_MODEL, OPTIONS, advise, default_action
from engine import analyze, comparisons, forecast


LEVELS = tuple(OPTIONS)
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
MODES = {
    "rules": "Бот подобрал советы по правилам магазина без обращения к ИИ.",
    "ai": "ИИ помог выбрать действия. Все суммы и сроки рассчитал бот по таблице.",
    "fallback": "Не удалось получить проверенный ответ ИИ. Бот подобрал советы по правилам магазина.",
}


def priority(item):
    level = min((LEVELS.index(f) for f in item["flags"]), default=len(LEVELS))
    return level, -forecast(item, 5)[1], -item["ads"], item["sku"]


def prepare(data, key="", model=DEFAULT_MODEL):
    report = analyze(data)
    report["id"] = token_hex(5)
    items = sorted(report["items"], key=priority)
    report["items"] = items
    report["advice"] = advise([i for i in items if i["flags"] or i["growth"]], key, model)
    if key or model == LOCAL_MODEL:
        report["advice"]["model"] = model
    return report


def num(x, digits=1):
    s = f"{x:,.{digits}f}".replace(",", " ")
    return (s.rstrip("0").rstrip(".") if "." in s else s).replace(".", ",")


def cash(x):
    return num(x, 2) + " ₽"


def plural(n, one, few, many):
    if n != int(n):
        return few
    if 11 <= n % 100 <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def duration(n):
    if n == 1.5:
        return "полтора дня"
    return f"{num(n, 2)} {plural(n, 'день', 'дня', 'дней')}"


def orders(n):
    return f"{num(n)} {plural(n, 'заказ', 'заказа', 'заказов')}"


def day(r, previous=False):
    d = date.fromisoformat(r["date"])
    if previous:
        d = d.fromordinal(d.toordinal() - 1)
    return f"{d.day} {MONTHS[d.month-1]}"


def product_label(item, *, compact=False):
    """В короткой кнопке при необходимости сокращаем только название."""
    name, sku = item["name"], item["sku"]
    if name == sku:
        return sku
    if compact and len(name) + 3 + len(sku) > 32:
        room = 32 - len(sku) - 3
        if room < 5:
            return sku
        name = name[:room-1].rstrip() + "…"
    return f"{name} · {sku}"


def ad_share(i):
    x = i["drr"]
    if x is None:
        return "Выручки нет, поэтому долю расходов на рекламу посчитать нельзя."
    if not i["ads"]:
        return "Расходов на рекламу не было."
    if 15 < x < 15.05:
        return "На рекламу ушло чуть больше 15 ₽ из каждых 100 ₽ выручки."
    if 0 < x < .05:
        return "На рекламу ушло меньше 10 копеек из каждых 100 ₽ выручки."
    if x > 100:
        return f'На каждые 100 ₽ выручки потратили {num(x)} ₽ на рекламу.'
    return f'Из каждых 100 ₽ выручки на рекламу ушло {num(x)} ₽.'


def stock_fact(i):
    if not i["stock"]:
        return "На складе ничего не осталось."
    if i["cover"] is None:
        return f'В наличии {i["stock"]} шт. Без заказов срок рассчитать нельзя.'
    span = duration(round(i["cover"], 2)) if i["cover"] >= 1 else "неполный день"
    return f'Остаток — {i["stock"]} шт. Этого хватит на {span}.'


def change_in_orders(i):
    now, prev = i["orders"], i["prev_orders"]
    if i["window_days"] == 2:
        return f'{orders(now)}. Днём ранее — {prev}.'
    first = i["window_orders"] - prev - now
    before = f"по {prev} в день" if first == prev else f"{first} и {prev}"
    return f'{orders(now)}. В предыдущие два дня — {before}.'


def summary(i):
    """Только главная причина. В карточке доступны все три показателя."""
    flags = i["flags"]
    if "sold_out" in flags or "critical" in flags:
        return stock_fact(i)
    if "ad_waste" in flags:
        what = "Заказов нет" if not i["orders"] else "Выручки нет"
        return f'{what}, а на рекламу потратили {cash(i["ads"])}.'
    if "low" in flags:
        return stock_fact(i)
    if "high_drr" in flags:
        return ad_share(i) + " Ориентир — 15 ₽."
    if "drop" in flags:
        return change_in_orders(i)
    if i["growth"]:
        return "Заказов стало больше. Можно проверить, поможет ли реклама."
    return "Срочных действий нет."


def shortages(r, days):
    result = []
    for item in r["items"]:
        units, risk = forecast(item, days)
        if units:
            result.append((item, units, risk))
    return sorted(result, key=lambda row: -row[2])


def advice(r, i):
    # При открытии сохранённого отчёта без ИИ используем актуальные формулировки.
    if r["advice"]["mode"] != "ai" and (i["flags"] or i["growth"]):
        return default_action(i)
    return r["advice"]["actions"].get(i["sku"], "")


def revenue_change(r):
    amount = round(r["revenue"] - r["prev_revenue"], 2)
    if not amount:
        return f'Столько же, сколько {day(r, True)}.'
    direction = "больше" if amount > 0 else "меньше"
    pct = 100 * abs(amount) / r["prev_revenue"] if r["prev_revenue"] else None
    percent = f" ({num(pct)}%)" if pct and pct >= 0.05 else ""
    return f'На {cash(abs(amount))}{percent} {direction}, чем {day(r, True)}.'


def inventory_line(r):
    groups = comparisons(r)
    return f'В наличии — {len(groups["available"])}   ·   Нет на складе — {len(groups["out"])}'


def changes(r):
    g = comparisons(r)
    text = (f'Что изменилось · {day(r, True)} → {day(r)}\n'
            f'В наличии — {len(g["available"])}   ·   Нет на складе — {len(g["out"])}')
    if g["unknown"]:
        text += "\n\nНе хватает данных за прошлый день. Пришлите CSV заново для сравнения."
    else:
        text += (f'\n\nИзменились — {len(g["changed"])}   ·   Без изменений — {len(g["unchanged"])}\n'
                 'Сравнили остатки, заказы, выручку и расходы на рекламу.')
        for field, heading in (("ran_out", "Закончились"), ("restocked", "Снова в наличии")):
            ids = g[field]
            if ids:
                text += f'\n\n{heading} · {len(ids)}\n' + "\n".join(product_label(r["items"][n]) for n in ids[:3])
                if len(ids) > 3:
                    text += f'\nЕщё {len(ids) - 3} в списке ниже.'
        if not g["ran_out"] and not g["restocked"]:
            text += "\n\nСписок товаров в наличии за день не изменился."
    buttons = []
    for key, name in (("changed", "Изменились"), ("unchanged", "Без изменений"),
                      ("out", "Нет на складе"), ("available", "В наличии")):
        if g[key]:
            buttons.append([(f'{name} ({len(g[key])})', f'{key}.0')])
    return text, buttons


def difference_line(i):
    labels = {"stock": "Остаток", "orders": "Заказы", "revenue": "Выручка", "ads": "Реклама"}
    lines = []
    for key, label in labels.items():
        old, new = i["prev_" + key], i[key]
        if old != new:
            fmt = cash if key in ("ads", "revenue") else num
            lines.append(f'{label}  {fmt(old)} → {fmt(new)}')
    return "\n".join(lines) or f'Остаток {i["stock"]} шт. · {orders(i["orders"])}'


def contribution(r):
    def delta(i):
        return round(i["revenue"] - i["prev_revenue"], 2)

    def difference(value):
        if not value:
            return "без изменений"
        return f'на {cash(abs(value))} ' + ("больше" if value > 0 else "меньше")

    if len(r["items"]) < 2:
        return ""
    top = (max if r["revenue"] >= r["prev_revenue"] else min)(r["items"], key=delta)
    if not delta(top):
        return ""
    rest = round(r["revenue"] - r["prev_revenue"] - delta(top), 2)
    return (f'\n{product_label(top)} — {difference(delta(top))}.\n'
            f'Остальные товары — {difference(rest)}.')


def risk_total(rows):
    return cash(round(sum(x[2] for x in rows), 2))


def owner_text(r, days):
    text = (f'Собственник · {day(r)}\n{inventory_line(r)}\n\nВыручка за день — {cash(r["revenue"])}\n'
            f'{revenue_change(r)}' + contribution(r))
    rows = shortages(r, days)
    if rows:
        text += "\n\nКакие поставки ускорить"
        for i, qty, value in rows[:2]:
            span = round(i["cover"], 2)
            state = "нет на складе" if not i["stock"] else (
                f"хватит на {duration(span)}" if span >= 1 else "запаса меньше чем на день")
            mark = "🔴" if not i["stock"] else "🟠"
            text += f'\n{mark} {product_label(i)} — {state}.'
        if len(rows) > 2:
            text += f"\nЕщё позиций с нехваткой — {len(rows)-2}."
        if any(v for _, _, v in rows):
            text += (f'\n\nЕсли ждать поставку {duration(days)}\n'
                     f'Из-за нехватки товара можем недополучить около {risk_total(rows)} выручки.')
    elif not any(i["flags"] for i in r["items"]):
        text += "\n\nСрочных проблем с запасами, рекламой и заказами нет."
    else:
        text += "\n\nОткройте задачи менеджера, чтобы проверить товары."
    return text


def manager_text(r, problems):
    text = f'Менеджер · {day(r)}\n{inventory_line(r)}'
    if not problems:
        return text + "\n\nСрочных задач нет. Достаточно проверить следующую выгрузку."
    count = len(r["items"])
    text += f'\nНужно проверить {len(problems)} из {count} товаров.' if count > 1 else "\nПроверьте этот товар."
    for i in problems[:3]:
        marker, fact = "🟡", summary(i)
        if "sold_out" in i["flags"]:
            marker, fact = "🔴", "Нет на складе."
        elif "critical" in i["flags"]:
            marker = "🟠"
            if i["cover"] >= 1:
                fact = f'{i["stock"]} шт. хватит на {duration(round(i["cover"], 2))}.'
        elif "ad_waste" in i["flags"] and not i["orders"]:
            fact = f'На рекламу ушло {cash(i["ads"])}, заказов нет.'
        text += f'\n\n{marker} {product_label(i)}\n{fact}\n{advice(r, i)}'
    return text


def method(r):
    decision = r["advice"]
    if decision["mode"] == "ai" and decision.get("model") == LOCAL_MODEL:
        scope = "для первых 15 товаров, для остальных действуют правила" if len(decision["actions"]) > 15 else "из проверенного списка"
        return f"Локальный ИИ Qwen выбрал советы {scope}. Суммы и сроки бот рассчитал по таблице."
    if decision["mode"] == "rules" and not decision["actions"]:
        return "Нет задач или точек роста. Вызывать ИИ не потребовалось."
    return MODES[decision["mode"]]


def stats(r):
    text = (f'Продажи за {day(r)}\n\nСколько продали\n'
            f'{day(r, True)} — {cash(r["prev_revenue"])}, {orders(r["prev_orders"])}.\n'
            f'{day(r)} — {cash(r["revenue"])}, {orders(r["orders"])}.')
    if r["prev_revenue"] and r["revenue"] != r["prev_revenue"]:
        pct = 100 * abs(r["revenue"] - r["prev_revenue"]) / r["prev_revenue"]
        direction = "выше" if r["revenue"] > r["prev_revenue"] else "ниже"
        text += f'\nВыручка {direction} на {num(pct, 2)}%.'
    if len(r["items"]) > 1:
        top = max(r["items"], key=lambda i: abs(i["revenue"] - i["prev_revenue"]))
        old, new = round(r["prev_revenue"] - top["prev_revenue"], 2), round(r["revenue"] - top["revenue"], 2)
        if top["revenue"] != top["prev_revenue"]:
            text += (f'\n\nБольше всего изменилась выручка по товару «{product_label(top)}»\n'
                     f'Было {cash(top["prev_revenue"])}, стало {cash(top["revenue"])}.\n'
                     f'Остальные товары вместе — с {cash(old)} до {cash(new)}.')
            if old and old != new:
                text += f' Это на {num(100*abs(new-old)/old)}% ' + ('меньше.' if new < old else 'больше.')
    text += (f'\n\nРасходы на рекламу — {cash(r["ads"])}\n{ad_share(r)}'
             '\n\nВыручка и прибыль\nВыручка — сумма продаж. Чтобы узнать прибыль, '
             'нужно вычесть закупку, доставку, комиссии и другие расходы. В файле есть только расходы на рекламу.'
             '\n\nКак подготовлена сводка\n' + method(r))
    return text


def detail(r, index):
    i = r["items"][index]
    label = i["name"]
    if label != i["sku"]:
        label += f'\nАртикул {i["sku"]}'
    text = f'{label}\n\nЗаказы за {day(r)}\n{change_in_orders(i)}'
    if i["change"] is not None and i["change"]:
        direction = "больше" if i["change"] > 0 else "меньше"
        base = " среднего за эти два дня" if i["window_days"] == 3 else ", чем днём ранее"
        text += f' Это на {num(abs(i["change"]), 1)}% {direction}{base}.'
    if "sold_out" in i["flags"] and "drop" in i["flags"]:
        text += "\nБез товара на складе трудно понять, упал ли спрос."
    text += f'\n\nНа сколько хватит товара\n{stock_fact(i)}'
    if i["avg"]:
        text += (f' За {duration(i["window_days"])} продали {i["window_orders"]} шт., '
                 f'в среднем {num(i["avg"], 2)} в день.')
    text += f'\n\nРеклама за {day(r)}\nПотратили {cash(i["ads"])} при выручке {cash(i["revenue"])}. {ad_share(i)}'
    if "high_drr" in i["flags"]:
        text += " Ориентир магазина — 15 ₽ из 100 ₽."
    if i["growth"]:
        text += ("\n\nПочему стоит попробовать рекламу\nЗаказов стало больше при достаточном запасе. "
                 "Три дня подряд на рекламу уходило не больше 10 ₽ из каждых 100 ₽ выручки.")
    if action := advice(r, i):
        text += "\n\nЧто сделать\n" + action
        if i["growth"]:
            text += " Сравните заказы до и после теста. Остановите рекламу, если исчерпали бюджет."
    return text


def supply(r, days, page, explain=False):
    rows = shortages(r, days)
    if not rows:
        text = f'Поставка через {duration(days)}\n\nПри прежнем темпе продаж запаса хватит до поставки.'
        if any(i["cover"] is None for i in r["items"]):
            text = (f'Поставка через {duration(days)}\n\nПо товарам с продажами нехватки не ожидается.'
                    '\nПо товарам без заказов данных для прогноза нет.')
        return text, []
    if explain:
        text = (f'Откуда взялись {risk_total(rows)}\n\n'
                'Берём среднюю выручку за день и умножаем на время, когда товара уже не будет на складе.')
    else:
        text = f'Поставка через {duration(days)}\nЭти товары закончатся раньше или уже закончились.'
    for i, qty, amount in rows[page*4:page*4+4]:
        text += f'\n\n{product_label(i)}\n'
        if explain:
            gap = days - i["cover"]
            daily = i["window_cents"] / (100 * i["window_days"])
            gap_text = duration(round(gap, 2)) if gap >= 0.01 else "меньше суток"
            text += (f'Без товара — {gap_text}. В среднем за день продавали на {cash(round(daily,2))}.\n'
                     f'Можем недополучить около {cash(round(amount) if amount >= 1 else amount)}.')
        else:
            text += f'На складе {i["stock"]} шт. До поставки может не хватить {qty} шт.'
    if explain:
        text += (f'\n\nИтого за {duration(days)} — около {risk_total(rows)}\n'
                 'Это возможная выручка при прежнем спросе и ценах. Деньги ещё не потеряны. '
                 'Если привезти товар раньше, часть заказов можно сохранить.')
    else:
        text += (f'\n\nСколько выручки можем недополучить\nОколо {risk_total(rows)} за {duration(days)}, '
                 'если спрос и цены останутся прежними.')
    prefix = "math" if explain else "supply"
    buttons = page_nav(page, len(rows), f"{prefix}.{days}", size=4)
    if explain:
        buttons.append([("К прогнозу поставки", f"supply.{days}")])
    else:
        buttons.append([("Как посчитали сумму?", f"math.{days}")])
    return text, buttons


def page_nav(page, count, prefix, size=6):
    row = []
    if page:
        row.append(("‹ Назад", f"{prefix}.{page-1}"))
    if (page+1)*size < count:
        row.append(("Далее ›", f"{prefix}.{page+1}"))
    return [row] if row else []


def screen(r, view="manager"):
    """Срок передаём в кнопках текущего сообщения, не меняя исходный отчёт."""
    command, _, selected = view.partition("~")
    action, *params = command.split(".")
    numbers = [int(p) for p in params] + [0]
    pos = numbers[0]
    days = pos if action in ("supply", "math") else int(selected or 5)
    if not 1 <= days <= 60 or min(numbers) < 0:
        raise ValueError("Укажите срок от 1 до 60 дней.")
    items = r["items"]
    problems = [i for i in items if i["flags"]]
    ideas = [i for i in items if i["growth"]]
    buttons = []
    if action in ("owner", "manager"):
        if action == "owner":
            text = owner_text(r, days)
            rows = shortages(r, days)
            if rows and any(v for _, _, v in rows):
                buttons.append([(f"Откуда {risk_total(rows)}?", f"math.{days}")])
            buttons.append([("Продажи и реклама", "stats")])
        else:
            text = manager_text(r, problems)
            if problems:
                buttons.append([(f"Все задачи ({len(problems)})", "tasks.0")])
        if ideas:
            i = ideas[0]
            text += (f'\n\n🟢 {product_label(i)}\n{orders(i["orders"])}. '
                     f'На {num(i["change"])}% больше среднего за 2 дня.')
            if len(ideas) == 1:
                buttons.append([("Что стоит продвигать?", f"item.{items.index(ideas[0])}")])
            else:
                buttons.append([("Что стоит продвигать?", "ideas.0")])
        buttons.append([("Хватит ли запаса?", f"supply.{days}"), ("Все товары", "all.0")])
        buttons.append([("Что изменилось?", "changes")])
        if r["advice"]["mode"] == "fallback":
            text += "\n\nИИ недоступен. Бот выбрал советы по правилам магазина."
    elif action == "changes":
        text, buttons = changes(r)
    elif action in ("changed", "unchanged", "available", "out"):
        ids = comparisons(r)[action]
        title = {"changed": "Изменились", "unchanged": "Без изменений",
                 "out": "Нет на складе", "available": "В наличии"}[action]
        dates = f'{day(r, True)} → {day(r)}' if action in ("changed", "unchanged") else day(r)
        text = f'{title} · {dates}'
        for index in ids[pos*4:pos*4+4]:
            i = items[index]
            line = difference_line(i) if action in ("changed", "unchanged") else stock_fact(i)
            text += f'\n\n{product_label(i)}\n{line}'
            buttons.append([(product_label(i, compact=True), f"item.{index}")])
        buttons += page_nav(pos, len(ids), action, size=4)
        buttons.append([("К изменениям", "changes")])
    elif action in ("all", "tasks", "ideas"):
        pool = {"all": items, "tasks": problems, "ideas": ideas}[action]
        text = {"all": "Все товары", "tasks": "Что проверить", "ideas": "Что стоит продвигать"}[action]
        text += " · " + day(r) + "\nНажмите на название, чтобы увидеть расчёт и совет."
        for k, i in enumerate(pool[pos*6:pos*6+6], pos*6):
            text += f'\n\n{k+1}. {product_label(i)}\n{summary(i)}'
            buttons.append([(f'{k+1}. {product_label(i, compact=True)}', f"item.{items.index(i)}")])
        buttons += page_nav(pos, len(pool), action)
    elif action == "item" and pos < len(items):
        text = detail(r, pos)
        buttons.append([("Все товары", f"all.{pos//6}")])
    elif action in ("supply", "math") and params:
        text, buttons = supply(r, days, numbers[1], action == "math")
        if action == "supply":
            buttons.append([(duration(n), f"supply.{n}") for n in (3, 5, 7)])
            text += "\n\nВыберите другой срок ниже или отправьте /supply 9 для расчёта на 9 дней."
    elif action == "stats":
        text = stats(r)
    else:
        raise ValueError("Сводка изменилась. Откройте её заново командой /last.")
    if action == "owner":
        buttons.append([("Задачи менеджера", "manager")])
    elif action == "manager":
        buttons.append([("Итоги для собственника", "owner")])
    else:
        buttons.append([("Собственник", "owner"), ("Менеджер", "manager")])
    if days != 5:
        buttons = [[(label, cmd if cmd.startswith(("math.", "supply.")) else f"{cmd}~{days}")
                    for label, cmd in row] for row in buttons]
    return text, buttons
