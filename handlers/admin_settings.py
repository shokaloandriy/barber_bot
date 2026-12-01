"""Барбер: години для запису (за замовчуванням закрито), послуги, товари допродажу,
нагадування, розсилка, посилання."""
import asyncio
import re
from datetime import date, timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
from cb import Bcast, Hours, ItCB, ItemEdit, SetCB, SetEdit, SvCB, SvcEdit, WhCB
from config import ADMIN_IDS
from utils import (WD_FULL, IsAdmin, btn, day_windows, e, fdate, money, outside_windows, parse_day,
                   parse_time, parse_windows, safe_edit, sdt, set_day_windows, to_int, today, windows_input,
                   windows_text)

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

SETTINGS_META = {
    "barber_name": ("Імʼя барбера / назва (бачать клієнти)", "text"),
    "default_remind_days": ("Через скільки днів після візиту нагадувати про стрижку (стандарт)", "int", 3, 180),
    "booking_days": ("На скільки днів уперед клієнти бачать вільний час", "int", 1, 60),
    "min_lead_min": ("Мінімум хвилин до початку, щоб клієнт міг записатися", "int", 0, 1440),
    "slot_step": ("Через скільки хвилин показувати вільний час клієнтам (15 або 30)", "int", 5, 120),
    "morning_time": ("Час ранкового звіту про день", "time"),
    "haircut_time": ("Час розсилки нагадувань «пора на стрижку»", "time"),
    "evening_time": ("Час вечірньої перевірки незакритих візитів", "time"),
    "info_text": ("Текст «📍 Контакти» для клієнтів (адреса, телефон, Instagram)", "text"),
}

HOURS_HELP = (
    "Формати:\n"
    "• <code>10:00-19:00</code> — проміжок: вільний час кожні 15 хв, а одразу після запису — впритул "
    "(запис 10:00–10:45 → наступний з 10:45, далі 11:00, 11:15 …)\n"
    "• <code>10:00-13:00 15:00-19:00</code> — кілька проміжків (перерва між ними)\n"
    "• <code>10:00 10:45 11:30 14:00</code> — лише ці конкретні години\n"
    "• <code>закрити</code> — закрити день для запису"
)


# ---------- головне меню ----------

def _home_kb():
    kb = InlineKeyboardBuilder()
    kb.row(btn("⏰ Години для запису", WhCB(a="menu")), btn("✂️ Послуги", SvCB(a="menu")))
    kb.row(btn("🛍 Товари допродажу", ItCB(a="menu")), btn("🔔 Нагадування", SetCB(a="menu", k="rem")))
    kb.row(btn("📲 Запис клієнтів", SetCB(a="menu", k="bk")), btn("📍 Контакти", SetCB(a="ed", k="info_text")))
    kb.row(btn("📣 Розсилка", "bc"), btn("🔗 Посилання", "lk"))
    return kb.as_markup()


async def home(m: Message, state: FSMContext) -> None:
    await state.clear()
    await m.answer("⚙️ <b>Налаштування</b>", reply_markup=_home_kb())


@router.callback_query(SetCB.filter((F.a == "menu") & (F.k == "home")))
async def home_cb(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(cb.message, "⚙️ <b>Налаштування</b>", _home_kb())
    await cb.answer()


def _back():
    return btn("⬅️ Налаштування", SetCB(a="menu", k="home"))


# ---------- нагадування та параметри запису ----------

async def _rem_screen():
    r24, r2 = await db.get_int("remind_24"), await db.get_int("remind_2")
    text = (
        "🔔 <b>Нагадування</b>\n\n"
        f"✂️ «Пора на стрижку»: через <b>{await db.get('default_remind_days')}</b> дн. після візиту, "
        f"о {await db.get('haircut_time')}\n"
        "<i>Інтервал можна змінити окремо для кожного клієнта в його картці.</i>\n\n"
        f"Перед візитом: за 24 год {'✅' if r24 else '❌'} · за 2 год {'✅' if r2 else '❌'}\n\n"
        f"🌅 Ранковий звіт барберу: {await db.get('morning_time')}\n"
        f"🌙 Перевірка незакритих візитів: {await db.get('evening_time')}"
    )
    kb = InlineKeyboardBuilder()
    kb.row(btn("⏱ Інтервал стрижки", SetCB(a="ed", k="default_remind_days")),
           btn("🕐 Час розсилки", SetCB(a="ed", k="haircut_time")))
    kb.row(btn(f"{'✅' if r24 else '❌'} За 24 год", SetCB(a="tog", k="remind_24")),
           btn(f"{'✅' if r2 else '❌'} За 2 год", SetCB(a="tog", k="remind_2")))
    kb.row(btn("🌅 Ранковий звіт", SetCB(a="ed", k="morning_time")),
           btn("🌙 Вечірня перевірка", SetCB(a="ed", k="evening_time")))
    kb.row(_back())
    return text, kb.as_markup()


async def _bk_screen():
    text = (
        "📲 <b>Запис клієнтів через бота</b>\n\n"
        f"Видно вільний час на <b>{await db.get('booking_days')}</b> дн. уперед\n"
        f"Записатися можна не пізніше ніж за <b>{await db.get('min_lead_min')}</b> хв до початку\n"
        f"Імʼя в привітанні: <b>{e(await db.get('barber_name'))}</b>\n\n"
        "<i>Клієнти бачать лише ті години, які ти відкрив у «⏰ Години для запису», "
        f"вільний час кожні <b>{await db.get('slot_step')}</b> хв, а одразу після кожного запису — впритул. "
        "Кожна заявка приходить тобі на підтвердження.</i>"
    )
    kb = InlineKeyboardBuilder()
    kb.row(btn("📅 Днів уперед", SetCB(a="ed", k="booking_days")),
           btn("⏱ Мін. запас", SetCB(a="ed", k="min_lead_min")))
    kb.row(btn("📏 Крок часу", SetCB(a="ed", k="slot_step")), btn("✏️ Імʼя", SetCB(a="ed", k="barber_name")))
    kb.row(_back())
    return text, kb.as_markup()


SCREENS = {"rem": _rem_screen, "bk": _bk_screen}
KEY_SCREEN = {"default_remind_days": "rem", "haircut_time": "rem", "morning_time": "rem", "evening_time": "rem",
              "booking_days": "bk", "min_lead_min": "bk", "slot_step": "bk", "barber_name": "bk"}


@router.callback_query(SetCB.filter((F.a == "menu") & F.k.in_(["rem", "bk"])))
async def screen(cb: CallbackQuery, callback_data: SetCB, state: FSMContext):
    await state.clear()
    text, kb = await SCREENS[callback_data.k]()
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(SetCB.filter(F.a == "tog"))
async def toggle(cb: CallbackQuery, callback_data: SetCB):
    await db.put(callback_data.k, 0 if await db.get_int(callback_data.k) else 1)
    text, kb = await _rem_screen()
    await safe_edit(cb.message, text, kb)
    await cb.answer("Збережено")


@router.callback_query(SetCB.filter(F.a == "ed"))
async def edit_prompt(cb: CallbackQuery, callback_data: SetCB, state: FSMContext):
    meta = SETTINGS_META.get(callback_data.k)
    if not meta:
        await cb.answer()
        return
    await state.clear()
    await state.set_state(SetEdit.value)
    await state.update_data(key=callback_data.k)
    current = await db.get(callback_data.k)
    hint = {"int": "Введи число.", "time": "Введи час, наприклад 09:00.", "text": "Надішли новий текст."}[meta[1]]
    kb = InlineKeyboardBuilder()
    kb.row(btn("✖️ Скасувати", "x"))
    await cb.message.answer(f"<b>{meta[0]}</b>\nЗараз: {e(current)}\n\n{hint}", reply_markup=kb.as_markup())
    await cb.answer()


@router.message(SetEdit.value, F.text)
async def edit_value(m: Message, state: FSMContext):
    key = (await state.get_data())["key"]
    meta = SETTINGS_META[key]
    kind = meta[1]
    if kind == "int":
        v = to_int(m.text)
        if v is None or not meta[2] <= v <= meta[3]:
            await m.answer(f"Потрібне число від {meta[2]} до {meta[3]}.")
            return
        value = v
    elif kind == "time":
        t = parse_time(m.text)
        if not t:
            await m.answer("Формат часу: 09:00")
            return
        value = t.strftime("%H:%M")
    else:
        value = m.text.strip()[:1500]
    await db.put(key, value)
    await state.clear()
    if key in KEY_SCREEN:
        text, kb = await SCREENS[KEY_SCREEN[key]]()
        await m.answer("✅ Збережено\n\n" + text, reply_markup=kb)
    else:
        await m.answer("✅ Збережено", reply_markup=_home_kb())


# ---------- години для запису ----------
# За замовчуванням кожен день закритий. Барбер сам відкриває конкретні дні й години.

PAGE = 14


async def hours_screen(offset: int = 0, prefix: str = ""):
    start = today() + timedelta(days=offset)
    lines = [prefix + "⏰ <b>Години для запису</b>",
             "<i>За замовчуванням усі дні закриті — клієнти бачать лише те, що ти відкрив.\n"
             "Тапни день, щоб відкрити або змінити години.</i>", ""]
    kb = InlineKeyboardBuilder()
    open_days = 0
    for i in range(PAGE):
        d = start + timedelta(days=i)
        ws = await day_windows(d)
        if ws:
            open_days += 1
            lines.append(f"🟢 <b>{fdate(d)}</b> — {windows_text(ws)}")
        kb.button(text=f"{'🟢' if ws else '🔒'} {fdate(d)}" + (f" · {windows_text(ws, short=True)}" if ws else ""),
                  callback_data=WhCB(a="d", v=d.isoformat()))
    if not open_days:
        lines.append("🔒 На ці дні запис закритий.")
    kb.adjust(2)
    nav = []
    if offset > 0:
        nav.append(btn("◀️ Раніше", WhCB(a="menu", v=str(max(0, offset - PAGE)))))
    if offset + PAGE < 60:
        nav.append(btn("Далі ▶️", WhCB(a="menu", v=str(offset + PAGE))))
    if nav:
        kb.row(*nav)
    kb.row(btn("✍️ Кілька днів одразу", WhCB(a="ov")))
    kb.row(btn("📋 Скопіювати цей тиждень на наступний", WhCB(a="cp")))
    kb.row(_back())
    return "\n".join(lines), kb.as_markup()


@router.callback_query(WhCB.filter(F.a == "menu"))
async def hours_menu(cb: CallbackQuery, callback_data: WhCB, state: FSMContext):
    await state.clear()
    text, kb = await hours_screen(int(callback_data.v or 0))
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(WhCB.filter(F.a == "d"))
async def hours_day(cb: CallbackQuery, callback_data: WhCB, state: FSMContext):
    d = date.fromisoformat(callback_data.v)
    if d < today():
        await cb.answer("Цей день уже минув", show_alert=True)
        return
    await state.clear()
    await state.set_state(Hours.wd)
    await state.update_data(day=d.isoformat())
    ws = await day_windows(d)
    last = await db.get("last_hours")
    kb = InlineKeyboardBuilder()
    if last and last != windows_input(ws):
        kb.row(btn(f"↩️ Як минулого разу: {last[:40]}", WhCB(a="last", v=d.isoformat())))
    if ws:
        kb.row(btn("🔒 Закрити день", WhCB(a="close", v=d.isoformat())))
    kb.row(btn("⬅️ До списку днів", WhCB(a="menu")))
    now_txt = windows_text(ws) if ws else "🔒 закрито"
    await cb.message.answer(
        f"🕘 <b>{WD_FULL[d.weekday()]}, {d:%d.%m}</b>\nЗараз: {now_txt}\n\n"
        f"Надішли години, які відкрити для запису.\n{HOURS_HELP}",
        reply_markup=kb.as_markup(),
    )
    await cb.answer()


async def _apply(d: date, ws) -> str:
    """Зберігає вікна дня і повертає рядок-результат (з попередженням про записи поза вікнами)."""
    await set_day_windows(d, ws)
    res = f"{'🟢' if ws else '🔒'} {fdate(d)} — {windows_text(ws) if ws else 'закрито'}"
    bad = await outside_windows(d, ws)
    if bad:
        res += "\n   ⚠️ поза годинами є записи: " + ", ".join(
            f"{sdt(a['start_at']):%H:%M} {e(a['cname'])}" for a in bad) + " — вони лишаються, перевір їх"
    return res


@router.message(Hours.wd, F.text)
async def hours_day_input(m: Message, state: FSMContext):
    ws = parse_windows(m.text)
    if ws is None:
        await m.answer("Не зрозумів 🤔\n\n" + HOURS_HELP)
        return
    d = date.fromisoformat((await state.get_data())["day"])
    if ws == "close":
        ws = []
    else:
        await db.put("last_hours", windows_input(ws))
    res = await _apply(d, ws)
    await state.clear()
    text, kb = await hours_screen(0, prefix=f"✅ Збережено\n{res}\n\n")
    await m.answer(text, reply_markup=kb)


@router.callback_query(WhCB.filter(F.a.in_(["last", "close"])))
async def hours_quick(cb: CallbackQuery, callback_data: WhCB, state: FSMContext):
    d = date.fromisoformat(callback_data.v)
    if callback_data.a == "close":
        ws = []
    else:
        ws = parse_windows(await db.get("last_hours"))
        if not ws or ws == "close":
            await cb.answer("Немає збережених годин", show_alert=True)
            return
    res = await _apply(d, ws)
    await state.clear()
    text, kb = await hours_screen(0, prefix=f"✅ Збережено\n{res}\n\n")
    await safe_edit(cb.message, text, kb)
    await cb.answer("Збережено")


@router.callback_query(WhCB.filter(F.a == "ov"))
async def multi_prompt(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Hours.override)
    kb = InlineKeyboardBuilder()
    kb.row(btn("✖️ Скасувати", "x"))
    await cb.message.answer(
        "✍️ <b>Кілька днів одразу</b> — кожен рядок окремо:\n\n"
        "<code>01.12 10:00-19:00</code>\n"
        "<code>02.12-05.12 10:00-13:00 15:00-19:00</code>\n"
        "<code>06.12 11:00 12:00 13:30</code>\n"
        "<code>07.12 закрити</code>",
        reply_markup=kb.as_markup(),
    )
    await cb.answer()


_DAY = r"\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?"


@router.message(Hours.override, F.text)
async def multi_input(m: Message, state: FSMContext):
    results, errors = [], []
    for line in [x.strip() for x in m.text.splitlines() if x.strip()]:
        mt = re.fullmatch(rf"({_DAY})(?:\s*-\s*({_DAY}))?\s+(.+)", line)
        d1 = parse_day(mt[1]) if mt else None
        d2 = (parse_day(mt[2]) if mt[2] else d1) if mt else None
        ws = parse_windows(mt[3]) if mt else None
        if not d1 or not d2 or d2 < d1 or (d2 - d1).days > 60 or ws is None or d1 < today():
            errors.append(e(line))
            continue
        ws = [] if ws == "close" else ws
        if ws:
            await db.put("last_hours", windows_input(ws))
        d = d1
        while d <= d2:
            results.append(await _apply(d, ws))
            d += timedelta(days=1)
    if not results:
        await m.answer("Не зрозумів жодного рядка. Приклад: <code>01.12 10:00-19:00</code>")
        return
    await state.clear()
    prefix = "✅ Збережено\n" + "\n".join(results)
    if errors:
        prefix += "\n\n❌ Не розібрав: " + "; ".join(errors)
    text, kb = await hours_screen(0, prefix=prefix + "\n\n")
    await m.answer(text, reply_markup=kb)


@router.callback_query(WhCB.filter(F.a == "cp"))
async def copy_week(cb: CallbackQuery, state: FSMContext):
    """Копіює години поточного тижня (пн–нд) на наступний. Дні, де години вже задані, не чіпає."""
    await state.clear()
    monday = today() - timedelta(days=today().weekday())
    copied, skipped = [], 0
    for i in range(7):
        src = monday + timedelta(days=i)
        dst = src + timedelta(days=7)
        ws = await day_windows(src)
        if not ws:
            continue
        if await day_windows(dst):
            skipped += 1
            continue
        copied.append(await _apply(dst, ws))
    if not copied and not skipped:
        await cb.answer("На цьому тижні немає відкритих днів — нічого копіювати", show_alert=True)
        return
    prefix = "📋 Скопійовано на наступний тиждень:\n" + ("\n".join(copied) if copied else "нічого")
    if skipped:
        prefix += f"\n<i>Пропущено днів, де години вже були задані: {skipped}</i>"
    text, kb = await hours_screen(0, prefix=prefix + "\n\n")
    await safe_edit(cb.message, text, kb)
    await cb.answer()


# ---------- послуги ----------

async def _svc_list():
    rows = await db.q("SELECT * FROM services WHERE active = 1 ORDER BY sort, id")
    kb = InlineKeyboardBuilder()
    for s in rows:
        kb.button(text=f"{s['name']} · {s['duration']} хв · {s['price']} грн", callback_data=SvCB(a="v", id=s["id"]))
    kb.adjust(1)
    kb.row(btn("➕ Додати послугу", SvCB(a="add")))
    kb.row(_back())
    return "✂️ <b>Послуги</b>\nТапни послугу, щоб змінити ціну, тривалість чи назву.", kb.as_markup()


async def _svc_card(sid: int):
    s = await db.q1("SELECT * FROM services WHERE id = ?", sid)
    kb = InlineKeyboardBuilder()
    kb.row(btn("💵 Ціна", SvCB(a="price", id=sid)), btn("⏱ Тривалість", SvCB(a="dur", id=sid)))
    kb.row(btn("✏️ Назва", SvCB(a="name", id=sid)), btn("🗑 Прибрати", SvCB(a="off", id=sid)))
    kb.row(btn("⬅️ Послуги", SvCB(a="menu")))
    return f"✂️ <b>{e(s['name'])}</b>\n⏱ {s['duration']} хв · 💵 {money(s['price'])}", kb.as_markup()


@router.callback_query(SvCB.filter(F.a == "menu"))
async def svc_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    text, kb = await _svc_list()
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(SvCB.filter(F.a == "v"))
async def svc_view(cb: CallbackQuery, callback_data: SvCB):
    text, kb = await _svc_card(callback_data.id)
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(SvCB.filter(F.a == "off"))
async def svc_off(cb: CallbackQuery, callback_data: SvCB):
    # не видаляємо фізично — щоб історія і фінанси старих візитів лишились коректними
    await db.ex("UPDATE services SET active = 0 WHERE id = ?", callback_data.id)
    text, kb = await _svc_list()
    await safe_edit(cb.message, text, kb)
    await cb.answer("Послугу прибрано з меню")


@router.callback_query(SvCB.filter(F.a == "add"))
async def svc_add_prompt(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(SvcEdit.add)
    await cb.message.answer("Нова послуга у форматі <code>Назва; хвилини; ціна</code>\n"
                            "Наприклад: <code>Камуфляж сивини; 30; 350</code>")
    await cb.answer()


@router.message(SvcEdit.add, F.text)
async def svc_add(m: Message, state: FSMContext):
    parts = [p.strip() for p in m.text.split(";")]
    if len(parts) != 3 or not parts[0] or to_int(parts[1]) is None or to_int(parts[2]) is None:
        await m.answer("Формат: <code>Назва; хвилини; ціна</code>")
        return
    dur, price = to_int(parts[1]), to_int(parts[2])
    if not 5 <= dur <= 480:
        await m.answer("Тривалість — від 5 до 480 хв.")
        return
    mx = await db.q1("SELECT COALESCE(MAX(sort), 0) + 1 v FROM services")
    await db.ex("INSERT INTO services(name, duration, price, sort) VALUES(?, ?, ?, ?)",
                parts[0][:60], dur, price, mx["v"])
    await state.clear()
    text, kb = await _svc_list()
    await m.answer("✅ Додано\n\n" + text, reply_markup=kb)


@router.callback_query(SvCB.filter(F.a.in_(["price", "dur", "name"])))
async def svc_field_prompt(cb: CallbackQuery, callback_data: SvCB, state: FSMContext):
    await state.clear()
    await state.set_state(SvcEdit.field)
    await state.update_data(sid=callback_data.id, field=callback_data.a)
    prompt = {"price": "Нова ціна (грн):", "dur": "Нова тривалість (хв):", "name": "Нова назва:"}[callback_data.a]
    await cb.message.answer(prompt)
    await cb.answer()


@router.message(SvcEdit.field, F.text)
async def svc_field(m: Message, state: FSMContext):
    data = await state.get_data()
    field, sid = data["field"], data["sid"]
    if field == "name":
        await db.ex("UPDATE services SET name = ? WHERE id = ?", m.text.strip()[:60], sid)
    else:
        v = to_int(m.text)
        if v is None or (field == "dur" and not 5 <= v <= 480):
            await m.answer("Введи коректне число.")
            return
        col = "price" if field == "price" else "duration"
        await db.ex(f"UPDATE services SET {col} = ? WHERE id = ?", v, sid)
    await state.clear()
    text, kb = await _svc_card(sid)
    await m.answer("✅ Збережено\n\n" + text, reply_markup=kb)


# ---------- товари допродажу ----------

async def _items_list():
    rows = await db.q("SELECT * FROM upsell_items WHERE active = 1 ORDER BY name")
    kb = InlineKeyboardBuilder()
    for it in rows:
        kb.button(text=f"{it['name']} · {it['price']} грн", callback_data=ItCB(a="v", id=it["id"]))
    kb.adjust(1)
    kb.row(btn("➕ Додати товар / послугу", ItCB(a="add")))
    kb.row(_back())
    return ("🛍 <b>Товари допродажу</b>\nЦе кнопки, які зʼявляються після закриття візиту. "
            "Тапни, щоб змінити ціну або прибрати."), kb.as_markup()


@router.callback_query(ItCB.filter(F.a == "menu"))
async def items_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    text, kb = await _items_list()
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(ItCB.filter(F.a == "v"))
async def item_view(cb: CallbackQuery, callback_data: ItCB):
    it = await db.q1("SELECT * FROM upsell_items WHERE id = ?", callback_data.id)
    kb = InlineKeyboardBuilder()
    kb.row(btn("💵 Ціна", ItCB(a="price", id=it["id"])), btn("🗑 Прибрати", ItCB(a="off", id=it["id"])))
    kb.row(btn("⬅️ Товари", ItCB(a="menu")))
    await safe_edit(cb.message, f"🛍 <b>{e(it['name'])}</b> · {money(it['price'])}", kb.as_markup())
    await cb.answer()


@router.callback_query(ItCB.filter(F.a == "off"))
async def item_off(cb: CallbackQuery, callback_data: ItCB):
    await db.ex("UPDATE upsell_items SET active = 0 WHERE id = ?", callback_data.id)
    text, kb = await _items_list()
    await safe_edit(cb.message, text, kb)
    await cb.answer("Прибрано")


@router.callback_query(ItCB.filter(F.a == "price"))
async def item_price_prompt(cb: CallbackQuery, callback_data: ItCB, state: FSMContext):
    await state.clear()
    await state.set_state(ItemEdit.price)
    await state.update_data(iid=callback_data.id)
    await cb.message.answer("Нова ціна (грн):")
    await cb.answer()


@router.message(ItemEdit.price, F.text)
async def item_price(m: Message, state: FSMContext):
    v = to_int(m.text)
    if v is None:
        await m.answer("Введи число.")
        return
    await db.ex("UPDATE upsell_items SET price = ? WHERE id = ?", v, (await state.get_data())["iid"])
    await state.clear()
    text, kb = await _items_list()
    await m.answer("✅ Збережено\n\n" + text, reply_markup=kb)


@router.callback_query(ItCB.filter(F.a == "add"))
async def item_add_prompt(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(ItemEdit.add)
    await cb.message.answer("Формат: <code>Назва; ціна</code>\nНаприклад: <code>Пудра для обʼєму; 320</code>")
    await cb.answer()


@router.message(ItemEdit.add, F.text)
async def item_add(m: Message, state: FSMContext):
    parts = [p.strip() for p in m.text.split(";")]
    if len(parts) != 2 or not parts[0] or to_int(parts[1]) is None:
        await m.answer("Формат: <code>Назва; ціна</code>")
        return
    await db.ex("INSERT INTO upsell_items(name, price) VALUES(?, ?)", parts[0][:60], to_int(parts[1]))
    await state.clear()
    text, kb = await _items_list()
    await m.answer("✅ Додано\n\n" + text, reply_markup=kb)


# ---------- розсилка ----------

async def _recipients():
    rows = await db.q("SELECT tg_id FROM clients WHERE tg_id IS NOT NULL AND bot_blocked = 0")
    return [r["tg_id"] for r in rows if r["tg_id"] not in ADMIN_IDS]


@router.callback_query(F.data == "bc")
async def bcast_prompt(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Bcast.msg)
    n = len(await _recipients())
    kb = InlineKeyboardBuilder()
    kb.row(btn("✖️ Скасувати", "x"))
    await cb.message.answer(
        f"📣 <b>Розсилка</b> — отримають {n} клієнтів.\n\n"
        "Надішли повідомлення так, як воно має виглядати: текст або фото з підписом.\n"
        "<i>Не зловживай: 1–2 розсилки на місяць, інакше блокуватимуть бота.</i>",
        reply_markup=kb.as_markup(),
    )
    await cb.answer()


@router.message(Bcast.msg)
async def bcast_preview(m: Message, state: FSMContext):
    await state.update_data(chat_id=m.chat.id, msg_id=m.message_id)
    await state.set_state(Bcast.confirm)
    n = len(await _recipients())
    kb = InlineKeyboardBuilder()
    kb.row(btn(f"✅ Надіслати {n} клієнтам", "bc_go"), btn("✖️ Скасувати", "x"))
    await m.answer("👆 Так побачать клієнти. Надсилаємо?", reply_markup=kb.as_markup())


@router.callback_query(Bcast.confirm, F.data == "bc_go")
async def bcast_go(cb: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    await cb.message.edit_text("⏳ Надсилаю…")
    await cb.answer()
    ok = fail = 0
    for uid in await _recipients():
        try:
            await bot.copy_message(uid, data["chat_id"], data["msg_id"])
            ok += 1
        except TelegramRetryAfter as err:
            await asyncio.sleep(err.retry_after)
            try:
                await bot.copy_message(uid, data["chat_id"], data["msg_id"])
                ok += 1
            except Exception:  # noqa: BLE001
                fail += 1
        except TelegramForbiddenError:
            await db.ex("UPDATE clients SET bot_blocked = 1 WHERE tg_id = ?", uid)
            fail += 1
        except Exception:  # noqa: BLE001
            fail += 1
        await asyncio.sleep(0.05)
    await cb.message.answer(f"📣 Розсилку завершено: доставлено {ok}, не вдалося {fail}.")


# ---------- посилання ----------

@router.callback_query(F.data == "lk")
async def links(cb: CallbackQuery, bot: Bot):
    me = await bot.get_me()
    u = me.username
    lines = [
        "🔗 <b>Посилання на бота з міткою джерела</b>",
        "Став різні посилання в різні місця — у картці клієнта й у звіті буде видно, звідки він прийшов.", "",
        f"Instagram (шапка профілю):\n<code>https://t.me/{u}?start=insta</code>",
        f"TikTok:\n<code>https://t.me/{u}?start=tiktok</code>",
        f"QR-код на дзеркалі / візитці:\n<code>https://t.me/{u}?start=qr</code>",
        f"Google Maps:\n<code>https://t.me/{u}?start=maps</code>",
        f"Від друга:\n<code>https://t.me/{u}?start=friend</code>",
        "", "Мітку можна придумати свою: латиниця, цифри, _ або -.",
    ]
    kb = InlineKeyboardBuilder()
    kb.row(_back())
    await safe_edit(cb.message, "\n".join(lines), kb.as_markup())
    await cb.answer()
