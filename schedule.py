"""Одна сводка за локальный календарный день. Часы и хранение задаёт бот."""

import re
from datetime import datetime, timedelta


def parse_time(value: str) -> str:
    value = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("Введите время от 00:00 до 23:59, например 9:30 или 09:30.")
    return value.zfill(5)


def defaults(now: datetime) -> dict:
    initial = {"enabled": False, "time": "10:00", "role": "manager", "last_sent": ""}
    return configure(initial, now, enabled=True)


def configure(settings: dict, now: datetime, *, at=None, enabled=None, role=None) -> dict:
    result = settings.copy()
    if at is not None:
        result["time"] = parse_time(at)
    if enabled is not None:
        result["enabled"] = enabled
    if role is not None:
        if role not in ("manager", "owner"):
            raise ValueError("Выберите сводку для менеджера или собственника.")
        result["role"] = role
    if result["time"] != settings["time"] or (result["enabled"] and not settings["enabled"]):
        # При создании расписания или повторном включении пропускаем прошедшую минуту.
        first = now.date()
        if now.strftime("%H:%M") > result["time"]:
            first += timedelta(days=1)
        result["start_on"] = first.isoformat()
    return result


def due(settings: dict, now: datetime) -> bool:
    today = now.date().isoformat()
    if not settings["enabled"] or today < settings["start_on"] or today <= settings["last_sent"]:
        return False
    hour, minute = map(int, settings["time"].split(":"))
    elapsed = (now.hour - hour) * 60 + now.minute - minute
    return 0 <= elapsed < 60


def mark_sent(settings: dict, now: datetime) -> dict:
    return {**settings, "last_sent": now.date().isoformat()}
