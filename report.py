"""Один набор фактов для обоих читателей. Кнопки только меняют представление."""
from datetime import date
from secrets import token_hex

from advisor import DEFAULT_MODEL, OPTIONS, advise
from engine import analyze, forecast


LEVELS = tuple(OPTIONS)
TITLES = {
    "sold_out": "товар закончился", "critical": "запаса меньше 3 дней",
    "ad_waste": "расходы без выручки", "high_drr": "ДРР выше 15%",
    "drop": "падение заказов от 30%", "low": "запаса меньше недели",
}
MODES = {"rules": "По правилам", "ai": "Выбор действий с AI",
         "fallback": "AI не ответил или ответ отклонён · по правилам"}


def priority(item):
    level = min((LEVELS.index(f) for f in item["flags"]), default=len(LEVELS))
    return level, -forecast(item, 5)[1], -item["ads"], item["sku"]


def prepare(data, key="", model=DEFAULT_MODEL):
    report = analyze(data)
    report["id"] = token_hex(5)
    items = sorted(report["items"], key=priority)
    report["items"] = items
    report["advice"] = advise([i for i in items if i["flags"] or i["growth"]], key, model)
    if key:
        report["advice"]["model"] = model
    return report


def num(x, digits=1):
    s = f"{x:,.{digits}f}".replace(",", " ")
    return (s.rstrip("0").rstrip(".") if "." in s else s).replace(".", ",")


def cash(x):
    return num(x, 2) + " ₽"


def pct(x):
    return "нет базы" if x is None else num(x, 2) + "%"


def diff(new, old):
    if not old:
        return "с нулевой базы" if new else "без изменений"
    return ("+" if new > old else "") + pct(100 * (new - old) / old)


def label(i):
    return i["sku"] if i["sku"] == i["name"] else f'{i["name"]} · {i["sku"]}'


def summary(i):
    lines = []
    for flag in i["flags"]:
        if flag == "sold_out":
            lines.append("остаток 0 шт.")
        elif flag in ("critical", "low"):
            lines.append(f'{i["stock"]} шт. на {num(i["cover"], 2)} дн.')
        elif flag == "ad_waste":
            lines.append(f'реклама {cash(i["ads"])} при нулевой выручке')
        elif flag == "high_drr":
            lines.append(f'ДРР {pct(i["drr"])} при пороге 15%')
        elif flag == "drop":
            lines.append(f'заказы {pct(i["change"])}')
    return " · ".join(lines) or ("кандидат на тест" if i["growth"] else "без сигналов")


def contribution(r):
    """Находим вклад в изменение выручки, не приписывая товару причину."""
    new, old = r["revenue"], r["prev_revenue"]
    if len(r["items"]) < 2:
        return ""
    def delta(i):
        return round(i["revenue"] - i["prev_revenue"], 2)
    item = (max if new >= old else min)(r["items"], key=delta)
    change = delta(item)
    if not change:
        return ""
    rest = round(new - item["revenue"], 2)
    prev = round(old - item["prev_revenue"], 2)
    money = ("+" if change > 0 else "") + cash(change)
    title = "Что скрывает рост" if new > old and rest < prev else "Вклад в динамику"
    return (f'\n\n{title}\n{label(item)}  {money}\n'
            f'Остальные вместе  {cash(prev)} → {cash(rest)} ({diff(rest, prev)})')


def shortages(r, days):
    result = []
    for item in r["items"]:
        units, risk = forecast(item, days)
        if units:
            result.append((item, units, risk))
    return sorted(result, key=lambda row: -row[2])


def headline(r, owner):
    day = date.fromisoformat(r["date"]).strftime("%d.%m.%Y")
    problems = [i for i in r["items"] if i["flags"]]
    ideas = [i for i in r["items"] if i["growth"]]
    actions = r["advice"]["actions"]
    if owner:
        text = (f'Собственник  /  {day}\n\n'
                f'Выручка  {cash(r["revenue"])} ({diff(r["revenue"], r["prev_revenue"])} за день)\n'
                f'Заказы  {r["orders"]} ({diff(r["orders"], r["prev_orders"])})\n'
                f'Реклама  {cash(r["ads"])} · ДРР {pct(r["drr"])}')
        text += contribution(r)
        risk = shortages(r, 5)
        if risk:
            total = sum(v for _, _, v in risk)
            text += (f'\n\nЕсли поставка через 5 дней\nПод риском около {cash(total)} выручки '
                     f'при прежнем темпе и цене. Больше всего — {risk[0][0]["sku"]}.')
        if problems:
            text += f'\n\nТребуют проверки {len(problems)} из {len(r["items"])} товаров.'
    else:
        text = f'Менеджер  /  {day}\nНа проверке — {len(problems)} из {len(r["items"])} товаров'
        if problems:
            text += "\n\nС чего начать"
        for k, item in enumerate(problems[:3], 1):
            text += f'\n\n{k}. {label(item)}\n{summary(item)}\n→ {actions[item["sku"]]}'
        if len(problems) > 3:
            text += f"\n\nЕщё на проверке — {len(problems) - 3}. Откройте «Все товары»."
    if not problems:
        text += "\n\nОтклонений по заданным правилам нет."
    if ideas:
        i = ideas[0]
        text += (f'\n\nТочка роста · {label(i)}\nЗаказы +{pct(i["change"])} к среднему за 2 дня, '
                 f'ДРР {pct(i["drr"])}, запас на {num(i["cover"])} дн.\n')
        text += ("Проверить маржу и согласовать лимит на тест продвижения." if owner else actions[i["sku"]])
        if len(ideas) > 1:
            text += f"\nДругих кандидатов — {len(ideas) - 1}."
    return text + "\n\n" + MODES[r["advice"]["mode"]]


def detail(r, index):
    i = r["items"][index]
    reasons = [TITLES[flag] for flag in i["flags"]]
    if i["growth"]:
        reasons.append("заказы растут, доля рекламы низкая, есть запас для теста")
    n = i["window_days"]
    text = (f'{label(i)}\n{", ".join(reasons) or "Нет отклонений"}\n\n'
            f'Заказы за последний день — {i["orders"]}\n'
            f'База за предыдущие {n-1} дн. — {num(i["baseline"])} в день\n'
            f'Динамика  {diff(i["orders"], i["baseline"])}\n\n'
            f'Реклама / выручка\n{cash(i["ads"])} / {cash(i["revenue"])}')
    text += f' → {pct(i["drr"])}' if i["revenue"] else "\nПри нулевой выручке ДРР не определена."
    text += (f'\n\nТемп за {n} дн.\n{i["window_orders"]} / {n} ≈ {num(i["avg"], 2)} шт. в день\n'
             f'Остаток — {i["stock"]} шт.')
    text += f' ≈ {num(i["cover"], 2)} дн.' if i["avg"] else "\nБез продаж срок не оценить."
    if i["growth"]:
        previous = (i["window_cents"] / 100 - i["revenue"]) / (i["window_orders"] - i["orders"])
        text += (f'\n\nСредняя цена заказа  {cash(previous)} → {cash(i["revenue"]/i["orders"])}. '
                 "ДРР до 10% все три дня.\n\n"
                 "Гипотеза. Привлечём дополнительные заказы без скидки. "
                 "Сравните заказы и расходы с контрольным периодом. "
                 "Остановите тест при превышении согласованной ДРР.")
    if i["sku"] in r["advice"]["actions"]:
        text += "\n\n→ " + r["advice"]["actions"][i["sku"]]
    return text


def page_nav(page, count, prefix, size=6):
    row = []
    if page:
        row.append(("‹ Назад", f"{prefix}.{page-1}"))
    if (page+1)*size < count:
        row.append(("Далее ›", f"{prefix}.{page+1}"))
    return [row] if row else []


def screen(r, view="manager"):
    """Возвращает обычный текст и строки кнопок (подпись, команда)."""
    action, *params = view.split(".")
    numbers = [int(p) for p in params] + [0]
    pos = numbers[0]
    buttons = []
    items = r["items"]
    if action in ("owner", "manager"):
        text = headline(r, action == "owner")
        if action == "manager":
            for k, i in enumerate(items[:3]):
                if i["flags"]:
                    buttons.append([(f'Почему · {i["sku"]}', f"item.{k}")])
        for k, i in enumerate(items):
            if i["growth"]:
                buttons.append([(f'Гипотеза · {i["sku"]}', f'item.{k}')])
                break
    elif action == "all":
        text = "Все товары · нажмите на SKU для проверки расчётов"
        for k, i in enumerate(items[pos*6:pos*6+6], pos*6):
            text += f'\n\n{label(i)}\n{summary(i)}'
            buttons.append([(i["sku"], f"item.{k}")])
        buttons += page_nav(pos, len(items), "all")
    elif action == "item":
        text = detail(r, pos)
        buttons.append([("‹ К списку", f"all.{pos//6}")])
    elif action == "supply" and 1 <= pos <= 60:
        page = numbers[1]
        rows = shortages(r, pos)
        text = (f'До поставки · {pos} дн.\n'
                f'Выручка под риском ≈ {cash(sum(x[2] for x in rows))}\n'
                f'Дефицит по товарам — {sum(x[1] for x in rows)} шт.')
        for i, qty, value in rows[page*6:page*6+6]:
            text += f'\n\n{label(i)}\nНе хватит {qty} шт. · ≈ {cash(value)}'
        if not rows:
            text += "\n\nПри текущем темпе дефицита не ожидается."
        text += ("\n\nСценарий без промежуточных поставок. Берём средний темп и цену заказа. "
                 "Штуки округляем вверх, выручку считаем до округления. Свой срок — /supply 9.")
        buttons += page_nav(page, len(rows), f"supply.{pos}")
        buttons.append([(f"{n} дн.", f"supply.{n}") for n in (3, 5, 7)])
    else:
        raise ValueError("Неизвестный раздел.")
    buttons += [[("Собственник", "owner"), ("Менеджер", "manager")],
                [("Все товары", "all.0"), ("До поставки", "supply.5")]]
    return text, buttons
