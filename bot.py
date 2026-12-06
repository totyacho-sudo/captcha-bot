import asyncio
import os
import random

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.filters import ChatMemberUpdatedFilter, CommandStart, JOIN_TRANSITION
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

TOKEN = os.getenv("BOT_TOKEN")
TIMEOUT = 60  # секунд на ответ
ATTEMPTS = 3  # сколько попыток
# Текст приветствия. {user} заменится на ник со ссылкой на профиль
WELCOME = "👋 Привет, {user}! Добро пожаловать в группу. Рады тебя видеть!"

bot = Bot(TOKEN)
dp = Dispatcher()

# (chat_id, user_id) -> правильный ответ
pending: dict[tuple[int, int], dict] = {}


def make_task():
    a, b = random.randint(2, 15), random.randint(2, 15)
    op = random.choice(["+", "-", "*"])
    if op == "+":
        answer = a + b
    elif op == "-":
        answer = a - b
    else:
        a, b = random.randint(2, 9), random.randint(2, 9)
        answer = a * b
    options = {answer}
    while len(options) < 4:
        options.add(answer + random.randint(-6, 6))
    options = list(options)
    random.shuffle(options)
    return f"{a} {op} {b}", answer, options


def build_kb(user_id: int, options: list[int]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=str(o), callback_data=f"cap:{user_id}:{o}")
                for o in options
            ]
        ]
    )


def build_text(user, task: str, left: int) -> str:
    return (
        f"{user.mention_html()}, докажи, что ты не бот.\n"
        f"Сколько будет <b>{task}</b>?\n"
        f"Попыток: {left}. У тебя {TIMEOUT} секунд."
    )


async def kick(chat_id: int, user_id: int):
    await bot.ban_chat_member(chat_id, user_id)
    await bot.unban_chat_member(chat_id, user_id, only_if_banned=True)


async def timeout_kick(chat_id: int, user_id: int, msg_id: int):
    await asyncio.sleep(TIMEOUT)
    if pending.pop((chat_id, user_id), None) is not None:
        try:
            await kick(chat_id, user_id)
            await bot.delete_message(chat_id, msg_id)
        except Exception:
            pass


START_TEXT = (
    "👋 Привет! Я бот-капча: защищаю группу от спам-ботов.\n\n"
    "Как подключить меня к группе:\n"
    "1. Нажми кнопку ниже и выбери свою группу.\n"
    "2. Сделай меня <b>администратором</b> и включи права "
    "<b>«Блокировать пользователей»</b> и <b>«Удалять сообщения»</b>.\n\n"
    "Всё! Каждый новый участник получит пример: нужно выбрать верный ответ "
    f"за {TIMEOUT} сек (попыток: {ATTEMPTS}). "
    "Кто справится, того я поприветствую, остальных удалю из группы."
)


@dp.message(CommandStart(), F.chat.type == "private")
async def on_start(message: Message):
    me = await bot.get_me()
    url = (
        f"https://t.me/{me.username}?startgroup=true"
        "&admin=restrict_members+delete_messages"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="➕ Добавить в группу", url=url)]]
    )
    await message.answer(START_TEXT, reply_markup=kb, parse_mode="HTML")


@dp.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def on_join(event: ChatMemberUpdated):
    user = event.new_chat_member.user
    if user.is_bot:
        return
    chat_id = event.chat.id

    # запрещаем писать до прохождения капчи
    await bot.restrict_chat_member(
        chat_id, user.id, permissions=ChatPermissions(can_send_messages=False)
    )

    text, answer, options = make_task()
    pending[(chat_id, user.id)] = {"answer": answer, "left": ATTEMPTS}
    msg = await bot.send_message(
        chat_id,
        build_text(user, text, ATTEMPTS),
        reply_markup=build_kb(user.id, options),
        parse_mode="HTML",
    )
    asyncio.create_task(timeout_kick(chat_id, user.id, msg.message_id))


@dp.callback_query(F.data.startswith("cap:"))
async def on_answer(call: CallbackQuery):
    _, uid, value = call.data.split(":")
    uid, value = int(uid), int(value)
    chat_id = call.message.chat.id

    if call.from_user.id != uid:
        await call.answer("Это не твоя капча", show_alert=True)
        return

    state = pending.get((chat_id, uid))
    if state is None:
        await call.answer()
        return

    if value == state["answer"]:
        pending.pop((chat_id, uid), None)
        chat = await bot.get_chat(chat_id)
        await bot.restrict_chat_member(
            chat_id, uid, permissions=chat.permissions or ChatPermissions(can_send_messages=True)
        )
        await call.answer("Верно! Добро пожаловать")
        await call.message.delete()
        await bot.send_message(
            chat_id,
            WELCOME.format(user=call.from_user.mention_html()),
            parse_mode="HTML",
        )
        return

    state["left"] -= 1
    if state["left"] <= 0:
        pending.pop((chat_id, uid), None)
        await kick(chat_id, uid)
        await call.answer("Попытки закончились", show_alert=True)
        await call.message.delete()
        return

    text, answer, options = make_task()
    state["answer"] = answer
    await call.answer(f"Неверно. Осталось попыток: {state['left']}", show_alert=True)
    await call.message.edit_text(
        build_text(call.from_user, text, state["left"]),
        reply_markup=build_kb(uid, options),
        parse_mode="HTML",
    )


BASE_URL = os.getenv("RENDER_EXTERNAL_URL")  # Render задаёт сам
PORT = int(os.getenv("PORT", 10000))
ALLOWED = ["message", "chat_member", "callback_query"]


async def on_startup(bot: Bot):
    await bot.set_webhook(f"{BASE_URL}/webhook", allowed_updates=ALLOWED)


async def health(request):
    return web.Response(text="ok")


def main():
    dp.startup.register(on_startup)
    app = web.Application()
    app.router.add_get("/", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path="/webhook")
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
