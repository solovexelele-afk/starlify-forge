"""Экраны магазина в чате: каталог, товар, баланс, профиль, акции, оплата звёздами."""
import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, PreCheckoutQuery, WebAppInfo

import config
import db
import shop
from handlers import MENU, card, admin_kb, client_kb, kb, notify, notify_admins

router = Router()
log = logging.getLogger(__name__)
HOME_TEXT = "<b>Starlify Forge</b>\n\nБоты для Telegram и Discord и сайты под ключ."


def home():
    rows = []
    if config.APP_URL:
        rows.append([InlineKeyboardButton(text="Открыть магазин", web_app=WebAppInfo(url=config.APP_URL))])
    pairs = [[("Каталог", "shop"), ("Свой заказ", "new")], [("Мои заказы", "mine"), ("Акции", "sales")],
             [("Баланс", "bal"), ("Профиль", "profile")], [("Поддержка", "ask")]]
    rows += kb(*pairs).inline_keyboard
    links = [InlineKeyboardButton(text=text, url=url)
             for text, url in (("Отзывы", config.REVIEWS_URL), ("Чат отзывов", config.CHAT_URL)) if url]
    if links:
        rows.append(links)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show(call: CallbackQuery, text, markup):
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        await call.message.answer(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data == "shop")
async def catalog(call: CallbackQuery):
    rows = [[(c["name"], f"cat:{c['id']}")] for c in shop.CATALOG["categories"]]
    await show(call, "<b>Каталог</b>\n\nВыберите раздел.", kb(*rows, MENU))


@router.callback_query(F.data.startswith("cat:"))
async def category(call: CallbackQuery):
    cat = call.data[4:]
    rows = [[(f"{p['name']} · {p['stars']} ★", f"item:{p['id']}")] for p in shop.PRODUCTS.values() if p["cat"] == cat]
    name = next((c["name"] for c in shop.CATALOG["categories"] if c["id"] == cat), "Каталог")
    await show(call, f"<b>{name}</b>", kb(*rows, [("‹ Назад", "shop")]))


@router.callback_query(F.data.startswith("item:"))
async def item(call: CallbackQuery):
    p = shop.PRODUCTS.get(call.data[5:])
    if not p:
        return await call.answer("Товара больше нет", show_alert=True)
    items = "\n".join(f"• {x}" for x in p["items"])
    text = (f"<b>{p['name']}</b>\n{p['text']}\n\n{items}\n\nСрок: {p['days']}\n"
            f"Цена: <b>{p['stars']} ★</b>, {p['uah']} грн или {p['usdt']} USDT")
    await show(call, text, kb([("Заказать", f"buy:{p['id']}")], [("‹ Назад", f"cat:{p['cat']}")]))


@router.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery, bot: Bot):
    user = call.from_user
    name = f"@{user.username}" if user.username else user.full_name
    try:
        order, created = await shop.order_product(user.id, name, call.data[4:])
    except shop.ShopError as error:
        return await call.answer(str(error), show_alert=True)
    if created:
        await notify_admins(bot, "Новый заказ\n\n" + card(order, True), admin_kb(order))
    await show(call, card(order) + "\n\nВыберите оплату. Детали задачи напишите через «Поддержку».", client_kb(order))


# ---------------------------------------------------------------- профиль, баланс, акции
@router.callback_query(F.data == "profile")
async def profile(call: CallbackQuery):
    user = call.from_user
    stats = await db.rows("SELECT COUNT(*) AS n, COALESCE(SUM(paid),0) AS p FROM orders WHERE user_id=?", user.id)
    await show(call, f"<b>Профиль</b>\n\n{escape(user.full_name)}\nID: <code>{user.id}</code>\n"
                     f"Заказов: {stats[0]['n']}, оплачено: {stats[0]['p']}\nБаланс: {await shop.balance(user.id)} ★",
               kb([("Пополнить", "bal"), ("Мои заказы", "mine")], MENU))


@router.callback_query(F.data == "bal")
async def balance(call: CallbackQuery):
    rows = [[(f"+{n} ★", f"top:{n}") for n in (50, 150, 500)], [(f"+{n} ★", f"top:{n}") for n in (1000, 2500)]]
    await show(call, f"<b>Баланс: {await shop.balance(call.from_user.id)} ★</b>\n\nПополнение звёздами Telegram.",
               kb(*rows, MENU))


@router.callback_query(F.data.regexp(r"^top:\d{1,5}$"))
async def top(call: CallbackQuery, bot: Bot):
    try:
        link = await shop.topup_link(bot, int(call.data[4:]))
    except shop.ShopError as error:
        return await call.answer(str(error), show_alert=True)
    await show(call, "Счёт готов.", kb([("Оплатить звёздами", link)], MENU))


@router.callback_query(F.data == "sales")
async def sales(call: CallbackQuery):
    found = await db.rows("SELECT code, percent, uses FROM promos WHERE uses>0 ORDER BY percent DESC LIMIT 10")
    text = "\n".join(f"<code>{escape(p['code'])}</code>: −{p['percent']}%, осталось {p['uses']}" for p in found)
    await show(call, "<b>Акции</b>\n\n" + (text + "\n\nПромокод вводится в магазине на странице товара."
                                           if text else "Сейчас акций нет."), kb(MENU))


@router.message(Command("promo"))
async def promo_admin(message: Message, command: CommandObject):
    """/promo КОД процент количество; количество 0 выключает код."""
    if message.from_user.id not in config.ADMIN_IDS:
        return
    parts = (command.args or "").split()
    if len(parts) != 3 or not parts[0].isalnum() or not (parts[1].isdigit() and parts[2].isdigit()) \
            or not 1 <= int(parts[1]) <= 90:
        return await message.answer("Формат: <code>/promo START 10 50</code> (код, скидка 1–90%, сколько раз)")
    code, percent, uses = parts[0].upper()[:20], int(parts[1]), min(int(parts[2]), 100000)
    if not await db.run("UPDATE promos SET percent=?, uses=? WHERE code=?", percent, uses, code):
        await db.run("INSERT INTO promos (code, percent, uses) VALUES (?,?,?)", code, percent, uses)
    await message.answer(f"Промокод {code}: −{percent}%, использований: {uses}")


# ---------------------------------------------------------------- оплата звёздами и балансом
async def own(call: CallbackQuery):
    order = await db.order(int(call.data.split(":")[1]))
    return order if order and order["user_id"] == call.from_user.id else None


@router.callback_query(F.data.regexp(r"^stars:\d+$"))
async def pay_stars(call: CallbackQuery, bot: Bot):
    order = await own(call)
    if not shop.stars_payable(order):
        return await call.answer("Этот заказ сейчас нельзя оплатить", show_alert=True)
    link = await shop.stars_link(bot, order)
    await call.message.answer(f"Заказ №{order['id']}: {order['price_stars']} ★",
                              reply_markup=kb([("Оплатить звёздами", link)], MENU))
    await call.answer()


@router.callback_query(F.data.regexp(r"^wallet:\d+$"))
async def pay_balance(call: CallbackQuery, bot: Bot):
    order = await own(call)
    if not order:
        return await call.answer("Заказ не найден", show_alert=True)
    try:
        await shop.pay_from_balance(order)
    except shop.ShopError as error:
        return await call.answer(str(error), show_alert=True)
    order = await db.order(order["id"])
    await notify_admins(bot, f"Оплачено с баланса\n\n{card(order, True)}", admin_kb(order))
    await show(call, "Оплачено с баланса.\n\n" + card(order), client_kb(order))


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    kind, _, value = query.invoice_payload.partition(":")
    ok = query.currency == "XTR" and value.isdigit()
    if ok and kind == "order":
        order = await db.order(int(value))
        ok = (shop.stars_payable(order) and order["user_id"] == query.from_user.id
              and order["price_stars"] == query.total_amount)
    elif ok:
        ok = kind == "top" and int(value) == query.total_amount
    await query.answer(ok=ok, error_message=None if ok else "Счёт устарел, оформите заново.")


@router.message(F.successful_payment)
async def paid(message: Message, bot: Bot):
    payment = message.successful_payment
    kind, _, value = payment.invoice_payload.partition(":")
    user_id, charge = message.from_user.id, payment.telegram_payment_charge_id
    if kind == "top":
        if await shop.top_up(user_id, payment.total_amount, charge):
            await message.answer(f"Баланс пополнен: {await shop.balance(user_id)} ★", reply_markup=kb(MENU))
        return
    oid = int(value)
    changed = await db.run(
        "UPDATE orders SET paid=1, paid_by='звёзды', charge_id=?, status='work' WHERE id=? AND paid=0 AND status='priced'",
        charge, oid)
    order = await db.order(oid)
    if not changed:
        if order and order["charge_id"] == charge:
            return      # то же уведомление пришло повторно
        # заказ уже оплачен иначе или отменён: звёзды идут на баланс
        await shop.top_up(user_id, payment.total_amount, charge)
        return await notify(bot, user_id, "Этот заказ уже нельзя оплатить, звёзды зачислены на баланс.")
    await shop.count_promo(order)
    await message.answer("Оплата получена.\n\n" + card(order), reply_markup=client_kb(order))
    await notify_admins(bot, f"Оплачено звёздами\n\n{card(order, True)}", admin_kb(order))
