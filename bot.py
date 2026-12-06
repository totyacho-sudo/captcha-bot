import asyncio
import os
import random

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.filters import ChatMemberUpdatedFilter, JOIN_TRANSITION
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

TOKEN = os.getenv("BOT_TOKEN")
TIMEOUT = 60  # секунд на ответ

bot = Bot(TOKEN)
dp = Dispatcher()

# (chat_id, user_id) -> правильный ответ
pending: dict[tuple[int, int], int] = {}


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
    pending[(chat_id, user.id)] = answer
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=str(o), callback_data=f"cap:{user.id}:{o}"
                )
                for o in options
            ]
        ]
    )
    msg = await bot.send_message(
        chat_id,
        f"{user.mention_html()}, докажи, что ты не бот.\n"
        f"Сколько будет <b>{text}</b>?\n"
        f"У тебя {TIMEOUT} секунд.",
        reply_markup=kb,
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

    correct = pending.pop((chat_id, uid), None)
    if correct is None:
        await call.answer()
        return

    if value == correct:
        chat = await bot.get_chat(chat_id)
        await bot.restrict_chat_member(
            chat_id, uid, permissions=chat.permissions or ChatPermissions(can_send_messages=True)
        )
        await call.answer("Верно! Добро пожаловать")
    else:
        await kick(chat_id, uid)
        await call.answer("Неверно", show_alert=True)

    await call.message.delete()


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
