print("Бот бюджета запускается...")

import os
import json
import datetime
import random
from pathlib import Path
from datetime import time as dtime  # для расписания пушей

from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ===== НАСТРОЙКИ =====
DAILY_BUDGET_ADD = 2000               # сколько "падает" каждый новый день
DATA_FILE = "budget_data.json"        # файл для хранения статистики

# стартовый общий баланс (с учётом прошлых дней)
INITIAL_BALANCE = -157

# время ежедневного пуша (по локальному времени машины)
PUSH_TIME = dtime(hour=9, minute=0)   # 09:00


# ===== МЕНЮ-КЛАВИАТУРА =====
MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        [KeyboardButton("Статус"), KeyboardButton("История")],
    ],
    resize_keyboard=True
)


# ===== РАБОТА С ФАЙЛОМ ДАННЫХ =====

def load_data():
    path = Path(DATA_FILE)
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_data(data):
    path = Path(DATA_FILE)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def today_date():
    return datetime.date.today()


def today_key():
    return today_date().isoformat()


def ensure_chat_data(data: dict, chat_id: str):
    """
    Создаём структуру для чата, если её ещё нет,
    и приводим старые данные к актуальному формату.
    """
    tk = today_key()

    # 1) если чата вообще нет — создаём с нуля
    if chat_id not in data:
        data[chat_id] = {
            "balance": INITIAL_BALANCE,
            "last_date": tk,
            "days": {
                tk: {
                    "starting_balance": INITIAL_BALANCE,
                    "spent": 0,
                    "items": []
                }
            }
        }
        save_data(data)
        return data[chat_id]

    # 2) чаты есть, но структура может быть старой — чиним
    chat_data = data[chat_id]

    if not isinstance(chat_data, dict):
        chat_data = {
            "balance": INITIAL_BALANCE,
            "last_date": tk,
            "days": {}
        }

    # balance
    if "balance" not in chat_data or not isinstance(chat_data["balance"], (int, float)):
        chat_data["balance"] = INITIAL_BALANCE

    # last_date
    last_date = chat_data.get("last_date")
    if not isinstance(last_date, str):
        chat_data["last_date"] = tk

    # days
    days = chat_data.get("days")
    if not isinstance(days, dict):
        days = {}
    chat_data["days"] = days

    # сегодняшний день
    if tk not in days:
        days[tk] = {
            "starting_balance": chat_data["balance"],
            "spent": 0,
            "items": []
        }

    data[chat_id] = chat_data
    save_data(data)
    return chat_data


def rollover_if_needed(data: dict, chat_id: str) -> bool:
    """
    Проверяем, не наступил ли новый день.
    Если наступил — начисляем DAILY_BUDGET_ADD за каждый пропущенный день,
    создаём записи по дням и возвращаем True (чтобы можно было написать "дзинь").
    """
    chat_data = data[chat_id]

    last_date_str = chat_data.get("last_date")
    if not isinstance(last_date_str, str):
        chat_data["last_date"] = today_key()
        save_data(data)
        return False

    try:
        last_date = datetime.date.fromisoformat(last_date_str)
    except ValueError:
        chat_data["last_date"] = today_key()
        save_data(data)
        return False

    today = today_date()

    if today <= last_date:
        return False  # день не сменился

    days_diff = (today - last_date).days
    days = chat_data.setdefault("days", {})

    # За каждый прошедший день добавляем бюджет и создаём запись
    for i in range(1, days_diff + 1):
        day = last_date + datetime.timedelta(days=i)
        day_str = day.isoformat()

        chat_data["balance"] += DAILY_BUDGET_ADD

        days[day_str] = {
            "starting_balance": chat_data["balance"],
            "spent": 0,
            "items": []
        }

    chat_data["last_date"] = today_key()
    save_data(data)
    return True  # произошёл переход в новый день


def get_today_day_data(chat_data: dict):
    days = chat_data.setdefault("days", {})
    tk = today_key()
    if tk not in days:
        days[tk] = {
            "starting_balance": chat_data["balance"],
            "spent": 0,
            "items": []
        }
    return days[tk]


def get_yesterday_leftover(chat_data: dict):
    days = chat_data.get("days", {})
    y_date = today_date() - datetime.timedelta(days=1)
    y_key = y_date.isoformat()
    if y_key not in days:
        return None
    d = days[y_key]
    starting = d.get("starting_balance", 0)
    spent = d.get("spent", 0)
    return starting - spent


# ===== КОММЕНТАРИИ/ШУТКИ =====

def make_comment_for_today(starting_balance: int, spent_today: int) -> str:
    """Комментарий относительно сегодняшнего дня."""
    left_today = starting_balance - spent_today

    if left_today > DAILY_BUDGET_ADD:
        return random.choice([
            "Бюджет раздут, живём красиво 😎",
            "Можно даже не считать, пока всё очень спокойно 💃",
        ])
    elif 0 < left_today <= DAILY_BUDGET_ADD:
        return random.choice([
            "Аккуратно тратим, всё под контролем 👌",
            "Ещё есть куда разгуляться, но без фанатизма 😉",
        ])
    elif left_today == 0:
        return random.choice([
            "Сегодня попали ровно в ноль — магия ✨",
            "Баланс по дню идеальный. Бухгалтер шлёт респект 🧮",
        ])
    else:
        over = abs(left_today)
        return random.choice([
            f"Сегодня уже вышли за рамки на {over} ₽ 🥲",
            f"Лимит по дню пробит на {over} ₽. Но вы хотя бы помните, куда ушло? 😅",
        ])


# ===== ПУШ-НОТИФИКАЦИИ =====

async def daily_push(context) -> None:
    """
    Ежедневный пуш всем подписанным чатам.
    """
    data = load_data()
    subs = data.get("_subscriptions", [])

    if not subs:
        return

    for chat_id in subs:
        chat_id_str = str(chat_id)
        chat_data = ensure_chat_data(data, chat_id_str)

        # обновим день/баланс, если наступил новый
        new_day = rollover_if_needed(data, chat_id_str)
        chat_data = data[chat_id_str]
        day_data = get_today_day_data(chat_data)

        balance = chat_data["balance"]
        starting_balance = day_data["starting_balance"]
        spent_today = day_data["spent"]
        left_today = starting_balance - spent_today
        yesterday_leftover = get_yesterday_leftover(chat_data)

        parts = []

        if new_day:
            parts.append(
                f"Дзинь! Новый день 🎉\n"
                f"+{DAILY_BUDGET_ADD} ₽ к вашему балансу.\n\n"
            )

        if yesterday_leftover is not None:
            parts.append(f"Вчерашний остаток: {yesterday_leftover} ₽.\n")

        parts.append(
            f"Начальный баланс сегодня: {starting_balance} ₽.\n"
            f"Уже потрачено сегодня: {spent_today} ₽.\n"
            f"Остаток на сегодня: {left_today} ₽.\n"
            f"Текущий общий баланс: {balance} ₽.\n\n"
        )

        parts.append("Напоминалка: не забудьте записать траты 😉")

        try:
            await context.bot.send_message(
                chat_id=int(chat_id_str),
                text="".join(parts),
                reply_markup=MAIN_KEYBOARD
            )
        except Exception:
            # если чат недоступен/бот удалён — просто игнорируем
            continue

    save_data(data)


# ===== ХЕНДЛЕРЫ КОМАНД =====

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = str(update.message.chat_id)
    data = load_data()
    chat_data = ensure_chat_data(data, chat_id)

    rollover_if_needed(data, chat_id)
    save_data(data)
    chat_data = data[chat_id]

    day_data = get_today_day_data(chat_data)
    balance = chat_data["balance"]
    starting_balance = day_data["starting_balance"]

    await update.message.reply_text(
        "Привет! Я бот для учёта семейного бюджета 💸\n\n"
        f"Каждый новый день я автоматически добавляю {DAILY_BUDGET_ADD} ₽ к вашему балансу.\n"
        "В этом чате просто пишите сообщения с суммами.\n"
        "Например: «Магнит 850» или «Такси 430».\n\n"
        "Кнопки внизу помогают:\n"
        "• «Статус» — текущий день и баланс\n"
        "• «История» — краткая статистика\n\n"
        f"Сегодня: {today_key()}.\n"
        f"Текущий общий баланс: {balance} ₽.\n"
        f"Начальный баланс сегодняшнего дня: {starting_balance} ₽.",
        reply_markup=MAIN_KEYBOARD
    )


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = str(update.message.chat_id)
    data = load_data()
    chat_data = ensure_chat_data(data, chat_id)

    new_day = rollover_if_needed(data, chat_id)
    save_data(data)
    chat_data = data[chat_id]

    day_data = get_today_day_data(chat_data)

    balance = chat_data["balance"]
    starting_balance = day_data["starting_balance"]
    spent_today = day_data["spent"]
    left_today = starting_balance - spent_today
    yesterday_leftover = get_yesterday_leftover(chat_data)

    parts = []

    if new_day:
        parts.append(
            f"Дзинь! Новый день 🎉\n"
            f"+{DAILY_BUDGET_ADD} ₽ к вашему балансу.\n\n"
        )

    if yesterday_leftover is not None:
        parts.append(f"Вчерашний остаток: {yesterday_leftover} ₽.\n")

    parts.append(
        f"Начальный баланс сегодняшнего дня: {starting_balance} ₽.\n"
        f"Сегодня ({today_key()}) уже потрачено: {spent_today} ₽.\n"
        f"Остаток на сегодня: {left_today} ₽.\n"
        f"Текущий общий баланс (со всеми днями): {balance} ₽.\n\n"
    )

    parts.append(make_comment_for_today(starting_balance, spent_today))

    await update.message.reply_text("".join(parts), reply_markup=MAIN_KEYBOARD)


async def history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Краткая статистика по последним дням."""
    chat_id = str(update.message.chat_id)
    data = load_data()
    chat_data = ensure_chat_data(data, chat_id)
    days = chat_data.get("days", {})

    if not days:
        await update.message.reply_text("Пока нет ни одной записи по этому чату 📭")
        return

    day_keys = sorted(days.keys())[-7:]

    lines = ["Последние дни по бюджету:"]
    for dk in day_keys:
        d = days[dk]
        starting = d.get("starting_balance", 0)
        spent = d.get("spent", 0)
        left = starting - spent
        lines.append(
            f"{dk}: старт {starting} ₽, потрачено {spent} ₽, остаток {left} ₽"
        )

    await update.message.reply_text("\n".join(lines))


async def setbalance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Команда /setbalance <число> — вручную задать текущий общий баланс."""
    chat_id = str(update.message.chat_id)
    text = update.message.text.strip()
    parts = text.split()

    if len(parts) < 2:
        await update.message.reply_text(
            "Использование: /setbalance <число>\n"
            "Например: /setbalance -157 или /setbalance 1843"
        )
        return

    try:
        new_balance = int(parts[1])
    except ValueError:
        await update.message.reply_text("Баланс должен быть числом. Пример: /setbalance 1000")
        return

    data = load_data()
    chat_data = ensure_chat_data(data, chat_id)

    rollover_if_needed(data, chat_id)
    chat_data = data[chat_id]
    day_data = get_today_day_data(chat_data)

    spent_today = day_data["spent"]

    # баланс = starting_balance - spent_today
    # => starting_balance = balance + spent_today
    chat_data["balance"] = new_balance
    day_data["starting_balance"] = new_balance + spent_today

    save_data(data)

    left_today = day_data["starting_balance"] - spent_today

    await update.message.reply_text(
        f"Новый общий баланс установлен: {new_balance} ₽.\n"
        f"Начальный баланс сегодняшнего дня скорректирован до: {day_data['starting_balance']} ₽.\n"
        f"Сегодня уже потрачено: {spent_today} ₽.\n"
        f"Остаток на сегодня: {left_today} ₽.",
        reply_markup=MAIN_KEYBOARD
    )


async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Включить ежедневные пуши."""
    chat_id = str(update.message.chat_id)
    data = load_data()
    subs = data.setdefault("_subscriptions", [])
    if chat_id not in subs:
        subs.append(chat_id)
        save_data(data)
        await update.message.reply_text(
            "Окей, буду присылать ежедневные напоминания по бюджету 📲",
            reply_markup=MAIN_KEYBOARD
        )
    else:
        await update.message.reply_text(
            "Вы уже подписаны на ежедневные напоминания 😉",
            reply_markup=MAIN_KEYBOARD
        )


async def unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Выключить ежедневные пуши."""
    chat_id = str(update.message.chat_id)
    data = load_data()
    subs = data.setdefault("_subscriptions", [])
    if chat_id in subs:
        subs.remove(chat_id)
        save_data(data)
        await update.message.reply_text(
            "Окей, больше не буду слать напоминания 🙊",
            reply_markup=MAIN_KEYBOARD
        )
    else:
        await update.message.reply_text(
            "Вы и так не подписаны на пуши 😄",
            reply_markup=MAIN_KEYBOARD
        )


# ===== ОБРАБОТКА ЛЮБЫХ СООБЩЕНИЙ (ТРАТЫ + КНОПКИ) =====

async def handle_expense(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    text_raw = message.text or ""
    text = text_raw.strip()
    chat_id = str(message.chat_id)
    user_name = message.from_user.first_name or "Кто-то"

    # Кнопки меню (без слэшей)
    lower = text.lower()
    if lower == "статус":
        await status(update, context)
        return
    if lower == "история":
        await history(update, context)
        return

    # Ищем первое число в сообщении
    import re
    match = re.search(r"\d+", text)
    if not match:
        return  # нет суммы — игнорируем

    amount = int(match.group())

    data = load_data()
    chat_data = ensure_chat_data(data, chat_id)

    new_day = rollover_if_needed(data, chat_id)
    chat_data = data[chat_id]
    day_data = get_today_day_data(chat_data)

    if new_day:
        yesterday_leftover = get_yesterday_leftover(chat_data)
        msg = (
            f"Юхууу! Новый день 🌞\n"
            f"+{DAILY_BUDGET_ADD} ₽ к вашему балансу.\n"
            f"Начальный баланс на сегодня: {day_data['starting_balance']} ₽.\n"
        )
        if yesterday_leftover is not None:
            msg += f"Вчерашний остаток был: {yesterday_leftover} ₽.\n"
        await message.reply_text(msg, reply_markup=MAIN_KEYBOARD)

    time_str = datetime.datetime.now().strftime("%H:%M")
    day_data["spent"] += amount
    day_data["items"].append(
        {
            "time": time_str,
            "user": user_name,
            "text": text,
            "amount": amount,
        }
    )

    # уменьшаем общий баланс
    chat_data["balance"] -= amount

    save_data(data)

    starting_balance = day_data["starting_balance"]
    spent_today = day_data["spent"]
    left_today = starting_balance - spent_today
    balance = chat_data["balance"]

    summary = (
        f"{user_name}, записал расход {amount} ₽ 💰\n"
        f"Сегодня ({today_key()}) уже потрачено: {spent_today} ₽.\n"
        f"Остаток на сегодня: {left_today} ₽.\n"
        f"Текущий общий баланс: {balance} ₽.\n"
    )

    comment = make_comment_for_today(starting_balance, spent_today)

    await message.reply_text(summary + "\n" + comment, reply_markup=MAIN_KEYBOARD)


# ===== ЗАПУСК ПРИЛОЖЕНИЯ =====

token = os.environ.get("TELEGRAM_TOKEN")
if not token:
    raise RuntimeError("TELEGRAM_TOKEN не задан в переменных окружения")

app = ApplicationBuilder().token(token).build()

app = ApplicationBuilder().token(token).build()


app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("status", status))
app.add_handler(CommandHandler("history", history))
app.add_handler(CommandHandler("setbalance", setbalance))
app.add_handler(CommandHandler("subscribe", subscribe))
app.add_handler(CommandHandler("unsubscribe", unsubscribe))

# Все текстовые сообщения (и в личке, и в группах)
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_expense))

# Планировщик пушей
job_queue = app.job_queue
job_queue.run_daily(daily_push, time=PUSH_TIME)

print("Запускаю бота бюджета...")
app.run_polling()
