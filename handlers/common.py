"""Старт, меню (reply-кнопки), скасування, fallback. Підключається ПЕРШИМ і ОСТАННІМ (fallback)."""
import re

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

import db
import keyboards as K
from handlers import admin_book, admin_clients, admin_finance, admin_schedule, admin_settings, client
from middlewares import ask_phone
from utils import IsAdmin, e, ensure_client, is_admin, today

router = Router()
fallback = Router()


@router.message(CommandStart())
async def start(m: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    if is_admin(m.from_user.id):
        await m.answer(
            "💈 <b>Панель барбера</b>\n\n"
            "📅 Сьогодні — графік на день, закриття візитів\n"
            "🗓 Тиждень — огляд завантаження\n"
            "➕ Запис — записати клієнта вручну\n"
            "👥 Клієнти — база, пошук, кому час на стрижку\n"
            "💰 Фінанси — виручка і допродаж\n"
            "⚙️ Налаштування — години для запису, послуги, нагадування\n\n"
            "❗️ Клієнти бачать лише ті години, які ти відкрив: ⚙️ → ⏰ Години для запису "
            "(або кнопка «🕘 Відкрити години» в графіку дня).\n\n"
            "Подивитись бота очима клієнта: /client",
            reply_markup=K.ADMIN_MENU,
        )
        return
    src = command.args if command.args and re.fullmatch(r"[\w-]{1,32}", command.args) else None
    c = await ensure_client(m.from_user, source=src)
    barber = e(await db.get("barber_name"))
    hello = f"Привіт, {e(m.from_user.first_name)}! 👋\nЯ бот для запису до <b>{barber}</b>.\n\n"
    if not c["phone"]:
        # Барбер отримає сповіщення про нового клієнта вже з номером — у client.phone_input
        await m.answer(hello.strip(), reply_markup=ReplyKeyboardRemove())
        await ask_phone(state, m.answer)
        return
    await m.answer(hello + client.MENU_HINT, reply_markup=K.CLIENT_MENU)


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш Telegram ID: <code>{m.from_user.id}</code>")


@router.message(Command("admin"), IsAdmin())
async def admin_menu(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("💈 Панель барбера", reply_markup=K.ADMIN_MENU)


@router.message(Command("client"), IsAdmin())
async def client_mode(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("👀 Режим клієнта. Повернутись: /admin", reply_markup=K.CLIENT_MENU)


@router.message(Command("cancel"))
async def cancel_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Скасовано.", reply_markup=K.ADMIN_MENU if is_admin(m.from_user.id) else K.CLIENT_MENU)


@router.callback_query(F.data == "x")
async def cancel_cb(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await cb.message.edit_text("✖️ Скасовано.")
    except Exception:  # noqa: BLE001
        pass
    await cb.answer()


# ---------- reply-меню барбера (працює з будь-якого стану) ----------

@router.message(F.text == K.A_TODAY, IsAdmin())
async def a_today(m: Message, state: FSMContext):
    await state.clear()
    await admin_schedule.send_day(m, today())


@router.message(F.text == K.A_WEEK, IsAdmin())
async def a_week(m: Message, state: FSMContext):
    await state.clear()
    await admin_schedule.send_week(m)


@router.message(F.text == K.A_ADD, IsAdmin())
async def a_add(m: Message, state: FSMContext):
    await admin_book.start(m, state)


@router.message(F.text == K.A_CLIENTS, IsAdmin())
async def a_clients(m: Message, state: FSMContext):
    await admin_clients.home(m, state)


@router.message(F.text == K.A_FIN, IsAdmin())
async def a_fin(m: Message, state: FSMContext):
    await state.clear()
    await admin_finance.send(m)


@router.message(F.text == K.A_SETTINGS, IsAdmin())
async def a_settings(m: Message, state: FSMContext):
    await admin_settings.home(m, state)


# ---------- reply-меню клієнта ----------

@router.message(F.text == K.C_BOOK)
async def c_book(m: Message, state: FSMContext):
    await client.book_entry(m, state, m.from_user)


@router.message(F.text == K.C_MY)
async def c_my(m: Message, state: FSMContext):
    await state.clear()
    await client.my_list(m, m.from_user)


@router.message(F.text == K.C_PRICES)
async def c_prices(m: Message, state: FSMContext):
    await state.clear()
    await client.prices(m)


@router.message(F.text == K.C_CONTACTS)
async def c_contacts(m: Message, state: FSMContext):
    await state.clear()
    await client.contacts(m)


# ---------- fallback (підключається останнім) ----------

@fallback.message()
async def unknown_message(m: Message):
    if is_admin(m.from_user.id):
        await m.answer("Скористайся меню 👇", reply_markup=K.ADMIN_MENU)
    else:
        await m.answer("Оберіть дію в меню 👇", reply_markup=K.CLIENT_MENU)


@fallback.callback_query()
async def stale_button(cb: CallbackQuery):
    await cb.answer("Ця кнопка вже неактуальна. Почніть заново з меню.", show_alert=True)
