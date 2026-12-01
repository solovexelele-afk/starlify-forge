import logging
import re
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import db
import pay

router = Router()
router.message.filter(F.chat.type == "private")
log = logging.getLogger(__name__)

KINDS = {"tg": "Бот в Telegram", "ds": "Бот в Discord", "web": "Сайт", "other": "Другое"}
STATUS = {"new": "новый", "priced": "ждёт оплаты", "work": "в работе", "done": "готов", "declined": "отклонён",
          "cancelled": "отменён"}


class New(StatesGroup):
    task = State()
    budget = State()
    deadline = State()
    confirm = State()


class Talk(StatesGroup):
    question = State()   # клиент пишет разработчику
    answer = State()     # админ отвечает клиенту
    price = State()      # админ называет цену
    receipt = State()    # клиент присылает чек


def kb(*rows):
    builder = InlineKeyboardBuilder()
    for row in rows:
        line = InlineKeyboardBuilder()
        for text, data in row:
            if data.startswith("https://"):
                line.button(text=text, url=data)
            else:
                line.button(text=text, callback_data=data)
        line.adjust(len(row))
        builder.attach(line)
    return builder.as_markup()


MENU = [("‹ В меню", "menu")]
HOME = kb([("Заказать", "new")], [("Мои заказы", "mine"), ("Что делаю", "prices")], [("Написать мне", "ask")])
HOME_TEXT = "<b>Starlify Forge</b>\n\nДелаю ботов для Telegram и Discord и сайты. Опиши задачу, я отвечу с ценой и сроком."


def card(o, admin=False):
    price = ""
    if o["price_uah"]:
        price = f"\nЦена: <b>{o['price_uah']} грн</b>" + (f" или {o['price_usdt']} USDT" if o["price_usdt"] else "")
        price += "\nОплата: получена" if o["paid"] else "\nОплата: ещё нет"
    who = f"\nКлиент: {escape(o['username'])} (<code>{o['user_id']}</code>)" if admin else ""
    return (f"<b>Заказ №{o['id']}</b> · {STATUS[o['status']]}{who}\n{KINDS[o['kind']]}\n\n{escape(o['task'])}\n\n"
            f"Бюджет: {escape(o['budget'])}\nСрок: {escape(o['deadline'])}{price}")


def admin_kb(o):
    oid = o["id"]
    if o["status"] in ("done", "declined", "cancelled"):
        return kb([("Ответить", f"a:reply:{oid}")])
    return kb([("Назвать цену", f"a:price:{oid}"), ("Ответить", f"a:reply:{oid}")],
              [("В работу", f"a:work:{oid}"), ("Готов", f"a:done:{oid}"), ("Отклонить", f"a:declined:{oid}")])


def client_kb(o):
    rows = []
    if o["price_uah"] and not o["paid"] and o["status"] in ("priced", "work", "done"):
        pay_row = []
        if config.CARD_NUMBER:
            pay_row.append(("Картой (грн)", f"card:{o['id']}"))
        if config.PAY_KEY and o["price_usdt"]:
            pay_row.append(("Starlify Pay", f"spay:{o['id']}"))
        if pay_row:
            rows.append(pay_row)
    if o["status"] in ("new", "priced") and not o["paid"]:
        rows.append([("Отменить заказ", f"cancel:{o['id']}")])
    return kb(*rows, MENU)


async def notify(bot: Bot, chat_id, text, markup=None):
    try:
        await bot.send_message(chat_id, text, reply_markup=markup)
        return True
    except Exception:
        log.warning("Не доставлено %s", chat_id, exc_info=True)
        return False


async def notify_admins(bot, text, markup=None):
    for admin in config.ADMIN_IDS:
        await notify(bot, admin, text, markup)


async def mark_paid(bot, oid, how):
    """Отмечает оплату один раз и сообщает обеим сторонам."""
    changed = await db.run(
        "UPDATE orders SET paid=1, paid_by=?, status=CASE WHEN status='priced' THEN 'work' ELSE status END "
        "WHERE id=? AND paid=0", how, oid)
    if not changed:
        return False
    o = await db.order(oid)
    await notify(bot, o["user_id"], f"Оплата по заказу №{oid} получена. Спасибо!", client_kb(o))
    await notify_admins(bot, f"Оплачено ({how})\n\n{card(o, True)}", admin_kb(o))
    return True


# ---------------------------------------------------------------- меню
@router.message(CommandStart())
@router.message(Command("menu", "cancel"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(HOME_TEXT, reply_markup=HOME)


@router.message(Command("id"))
async def my_id(message: Message):
    await message.answer(f"Твой ID: <code>{message.from_user.id}</code>")


@router.message(Command("orders"))
async def admin_orders(message: Message, command: CommandObject):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    if command.args and command.args.isdigit():
        o = await db.order(int(command.args))
        return await message.answer(card(o, True) if o else "Нет такого заказа", reply_markup=admin_kb(o) if o else None)
    found = await db.rows("SELECT * FROM orders WHERE status IN ('new','priced','work') ORDER BY id DESC LIMIT 15")
    if not found:
        return await message.answer("Открытых заказов нет")
    for o in reversed(found):
        await message.answer(card(o, True), reply_markup=admin_kb(o))


@router.callback_query(F.data == "menu")
async def menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(HOME_TEXT, reply_markup=HOME)
    await call.answer()


@router.callback_query(F.data == "prices")
async def prices(call: CallbackQuery):
    await call.message.answer(
        "<b>Что делаю</b>\n\nБоты в Telegram: магазины, заявки, розыгрыши, оплата.\n"
        "Боты в Discord: модерация, роли, тикеты.\nСайты: лендинги, магазины, веб-приложения.\n\n"
        "Цена договорная: зависит от задачи, назову после описания.", reply_markup=kb([("Заказать", "new")], MENU))
    await call.answer()


@router.callback_query(F.data == "mine")
async def mine(call: CallbackQuery):
    found = await db.rows("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10", call.from_user.id)
    buttons = [[(f"№{o['id']} · {KINDS[o['kind']]} · {STATUS[o['status']]}", f"open:{o['id']}")] for o in found]
    await call.message.answer("Твои заказы:" if found else "Заказов пока нет.", reply_markup=kb(*buttons, MENU))
    await call.answer()


async def own_order(call: CallbackQuery):
    o = await db.order(int(call.data.split(":")[1]))
    if not o or o["user_id"] != call.from_user.id:
        await call.answer("Заказ не найден", show_alert=True)
        return None
    return o


@router.callback_query(F.data.regexp(r"^open:\d+$"))
async def open_order(call: CallbackQuery):
    if o := await own_order(call):
        await call.message.answer(card(o), reply_markup=client_kb(o))
        await call.answer()


@router.callback_query(F.data.regexp(r"^cancel:\d+$"))
async def cancel_order(call: CallbackQuery, bot: Bot):
    if not (o := await own_order(call)):
        return
    changed = await db.run(
        "UPDATE orders SET status='cancelled' WHERE id=? AND paid=0 AND status IN ('new','priced')", o["id"])
    await call.answer("Отменил" if changed else "Этот заказ уже не отменить", show_alert=True)
    if changed:
        await notify_admins(bot, f"Клиент отменил заказ №{o['id']}")


# ---------------------------------------------------------------- новый заказ
@router.callback_query(F.data == "new")
async def new_order(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer("Что нужно сделать?",
                              reply_markup=kb(*[[(name, f"kind:{key}")] for key, name in KINDS.items()], MENU))
    await call.answer()


@router.callback_query(F.data.regexp(r"^kind:(tg|ds|web|other)$"))
async def choose_kind(call: CallbackQuery, state: FSMContext):
    opened = await db.rows("SELECT COUNT(*) AS n FROM orders WHERE user_id=? AND status='new'", call.from_user.id)
    if opened[0]["n"] >= 3:
        return await call.answer("У тебя уже 3 заявки без ответа, подожди", show_alert=True)
    await state.set_state(New.task)
    await state.update_data(kind=call.data.split(":")[1])
    await call.message.answer("Опиши задачу: что должно уметь, для кого, есть ли примеры.", reply_markup=kb(MENU))
    await call.answer()


@router.message(New.task, F.text)
async def got_task(message: Message, state: FSMContext):
    await state.update_data(task=message.text[:2500])
    await state.set_state(New.budget)
    await message.answer("Какой бюджет? Можно написать «не знаю».", reply_markup=kb(MENU))


@router.message(New.budget, F.text)
async def got_budget(message: Message, state: FSMContext):
    await state.update_data(budget=message.text[:100])
    await state.set_state(New.deadline)
    await message.answer("К какому сроку нужно?", reply_markup=kb(MENU))


@router.message(New.deadline, F.text)
async def got_deadline(message: Message, state: FSMContext):
    data = await state.update_data(deadline=message.text[:100])
    await state.set_state(New.confirm)
    await message.answer(
        f"<b>Проверь заявку</b>\n\n{KINDS[data['kind']]}\n\n{escape(data['task'])}\n\n"
        f"Бюджет: {escape(data['budget'])}\nСрок: {escape(data['deadline'])}",
        reply_markup=kb([("Отправить", "send")], [("Заново", "new")], MENU))


@router.callback_query(New.confirm, F.data == "send")
async def send_order(call: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    user = call.from_user
    name = f"@{user.username}" if user.username else user.full_name
    oid = await db.create(user.id, name, data["kind"], data["task"], data["budget"], data["deadline"])
    o = await db.order(oid)
    await notify_admins(bot, "Новая заявка\n\n" + card(o, True), admin_kb(o))
    await call.message.answer(f"Заявка №{oid} отправлена. Отвечу здесь же.", reply_markup=kb(MENU))
    await call.answer()


# ---------------------------------------------------------------- оплата
@router.callback_query(F.data.regexp(r"^card:\d+$"))
async def pay_card(call: CallbackQuery, state: FSMContext):
    if not (o := await own_order(call)):
        return
    if o["paid"] or not o["price_uah"] or o["status"] in ("declined", "cancelled") or not config.CARD_NUMBER:
        return await call.answer("Оплата сейчас недоступна", show_alert=True)
    await state.set_state(Talk.receipt)
    await state.update_data(oid=o["id"])
    details = "\n".join(escape(x) for x in (config.CARD_BANK, config.CARD_HOLDER) if x)
    await call.message.answer(
        f"Переведи <b>{o['price_uah']} грн</b> на карту:\n<code>{escape(config.CARD_NUMBER)}</code>\n{details}\n\n"
        "Потом пришли сюда скриншот или PDF квитанции.", reply_markup=kb(MENU))
    await call.answer()


@router.message(Talk.receipt, F.photo | F.document)
async def got_receipt(message: Message, state: FSMContext, bot: Bot):
    oid = (await state.get_data())["oid"]
    await state.clear()
    o = await db.order(oid)
    if not o or o["paid"]:
        return await message.answer("Этот заказ уже оплачен или удалён.", reply_markup=kb(MENU))
    for admin in config.ADMIN_IDS:
        try:
            await message.copy_to(admin)
        except Exception:
            log.warning("Квитанция не доставлена %s", admin, exc_info=True)
    await notify_admins(bot, f"Квитанция по заказу №{oid} на {o['price_uah']} грн. Проверь поступление в банке.",
                        kb([("Деньги пришли", f"a:paid:{oid}"), ("Не пришли", f"a:nopay:{oid}")]))
    await message.answer("Получил квитанцию. Проверю поступление и напишу.", reply_markup=kb(MENU))


@router.callback_query(F.data.regexp(r"^spay:\d+$"))
async def pay_starlify(call: CallbackQuery):
    if not (o := await own_order(call)):
        return
    if o["paid"] or not o["price_usdt"] or o["status"] in ("declined", "cancelled") or not config.PAY_KEY:
        return await call.answer("Оплата сейчас недоступна", show_alert=True)
    await call.answer()
    try:
        invoice = await pay.get(o["invoice_id"]) if o["invoice_id"] else None
        if invoice and invoice["status"] == "paid":
            return await mark_paid(call.bot, o["id"], "Starlify Pay")
        if not invoice or invoice["status"] != "active":
            invoice = await pay.create(o["id"], o["price_usdt"])
            await db.run("UPDATE orders SET invoice_id=? WHERE id=?", invoice["invoice_id"], o["id"])
    except Exception:
        log.exception("Счёт по заказу %s", o["id"])
        return await call.message.answer("Не получилось выставить счёт. Попробуй чуть позже.")
    await call.message.answer(f"Счёт на <b>{o['price_usdt']} USDT</b>. После оплаты напишу сам.",
                              reply_markup=kb([("Оплатить", invoice["bot_url"])], MENU))


# ---------------------------------------------------------------- переписка
@router.callback_query(F.data == "ask")
async def ask(call: CallbackQuery, state: FSMContext):
    await state.set_state(Talk.question)
    await call.message.answer("Напиши сообщение, я отвечу здесь.", reply_markup=kb(MENU))
    await call.answer()


@router.message(Talk.question, F.text)
async def got_question(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    user = message.from_user
    name = f"@{user.username}" if user.username else user.full_name
    await notify_admins(bot, f"Вопрос от {escape(name)}\n\n{escape(message.text[:3000])}",
                        kb([("Ответить", f"a:to:{user.id}")]))
    await message.answer("Отправил.", reply_markup=kb(MENU))


# ---------------------------------------------------------------- админ
@router.callback_query(F.data.regexp(r"^a:(price|reply|work|done|declined|paid|nopay|to):\d+$"))
async def admin_action(call: CallbackQuery, state: FSMContext, bot: Bot):
    if call.from_user.id not in config.ADMIN_IDS:
        return await call.answer("Нет доступа", show_alert=True)
    _, action, number = call.data.split(":")
    if action == "to":
        await state.set_state(Talk.answer)
        await state.update_data(to=int(number))
        await call.message.answer("Напиши ответ.")
        return await call.answer()
    o = await db.order(int(number))
    if not o:
        return await call.answer("Нет такого заказа", show_alert=True)
    if action == "reply":
        await state.set_state(Talk.answer)
        await state.update_data(to=o["user_id"])
        await call.message.answer(f"Напиши ответ клиенту по заказу №{o['id']}.")
    elif action == "price":
        if o["paid"]:
            return await call.answer("Заказ уже оплачен", show_alert=True)
        await state.set_state(Talk.price)
        await state.update_data(oid=o["id"])
        await call.message.answer("Цена: гривны и, если нужен Starlify Pay, USDT через пробел.\n<code>1500 35</code>")
    elif action == "paid":
        done = await mark_paid(bot, o["id"], "карта")
        return await call.answer("Отметил" if done else "Уже отмечено")
    elif action == "nopay":
        if not o["paid"]:
            await notify(bot, o["user_id"], f"Оплату по заказу №{o['id']} пока не вижу. Проверь перевод.", client_kb(o))
    else:
        changed = await db.run(
            "UPDATE orders SET status=? WHERE id=? AND status IN ('new','priced','work') AND status!=?",
            action, o["id"], action)
        if not changed:
            return await call.answer("Статус уже изменён", show_alert=True)
        o = await db.order(o["id"])
        await notify(bot, o["user_id"], f"Заказ №{o['id']}: {STATUS[action]}.", client_kb(o))
        await call.message.answer(card(o, True), reply_markup=admin_kb(o))
    await call.answer()


@router.message(Talk.answer, F.text)
async def send_answer(message: Message, state: FSMContext, bot: Bot):
    target = (await state.get_data())["to"]
    await state.clear()
    ok = await notify(bot, target, f"<b>Ответ разработчика</b>\n\n{escape(message.text[:3500])}",
                      kb([("Написать в ответ", "ask")]))
    await message.answer("Отправил." if ok else "Не доставлено: клиент мог заблокировать бота.")


@router.message(Talk.price, F.text)
async def set_price(message: Message, state: FSMContext, bot: Bot):
    match = re.fullmatch(r"(\d{1,7})(?:\s+(\d{1,6}(?:[.,]\d{1,2})?))?", message.text.strip())
    if not match or int(match[1]) == 0:
        return await message.answer("Не понял. Пример: <code>1500 35</code> или просто <code>1500</code>")
    oid = (await state.get_data())["oid"]
    await state.clear()
    usdt = match[2].replace(",", ".") if match[2] else None
    # новая цена отменяет старый счёт
    changed = await db.run(
        "UPDATE orders SET price_uah=?, price_usdt=?, invoice_id=NULL, "
        "status=CASE WHEN status='new' THEN 'priced' ELSE status END "
        "WHERE id=? AND paid=0 AND status IN ('new','priced','work')", int(match[1]), usdt, oid)
    if not changed:
        return await message.answer("Цену уже не поменять: заказ закрыт или оплачен.")
    o = await db.order(oid)
    await notify(bot, o["user_id"], "Назвал цену по твоей заявке.\n\n" + card(o), client_kb(o))
    await message.answer("Цена отправлена клиенту.")


@router.message()
async def fallback(message: Message, state: FSMContext):
    if await state.get_state() == Talk.receipt.state:
        return await message.answer("Пришли квитанцию картинкой или файлом. Отмена: /cancel")
    if await state.get_state():
        return await message.answer("Напиши это текстом. Отмена: /cancel")
    await message.answer(HOME_TEXT, reply_markup=HOME)
