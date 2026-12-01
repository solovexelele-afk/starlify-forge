"""Логика магазина: каталог, заказы на товар, промокоды, баланс в звёздах, возвраты."""
import json
import logging
import time
from pathlib import Path

from aiogram.types import LabeledPrice

import db

log = logging.getLogger(__name__)
CATALOG = json.loads((Path(__file__).parent / "catalog.json").read_text(encoding="utf-8"))
PRODUCTS = {p["id"]: p for p in CATALOG["products"]}
OPEN_LIMIT = 5      # столько неоплаченных заказов может быть у одного человека


class ShopError(Exception):
    """Текст ошибки можно показывать покупателю."""


async def init():
    for column in ("product TEXT", "price_stars INTEGER", "promo TEXT", "charge_id TEXT"):
        try:
            await db.run(f"ALTER TABLE orders ADD COLUMN {column}")
        except Exception:
            pass      # колонка уже есть
    await db.run("CREATE TABLE IF NOT EXISTS balances (user_id BIGINT PRIMARY KEY, stars BIGINT NOT NULL DEFAULT 0)")
    await db.run("CREATE TABLE IF NOT EXISTS topups (charge_id TEXT PRIMARY KEY, user_id BIGINT, stars BIGINT, at BIGINT)")
    await db.run("CREATE TABLE IF NOT EXISTS promos (code TEXT PRIMARY KEY, percent INTEGER, uses INTEGER)")


# ---------------------------------------------------------------- промокоды
async def promo(code, user_id):
    """Процент скидки по коду или ShopError."""
    code = code.strip().upper()
    found = await db.rows("SELECT percent, uses FROM promos WHERE code=?", code)
    if not found or found[0]["uses"] <= 0:
        raise ShopError("Такого промокода нет или он закончился")
    used = await db.rows("SELECT id FROM orders WHERE user_id=? AND promo=? AND status NOT IN ('cancelled','declined')",
                         user_id, code)
    if used:
        raise ShopError("Вы уже использовали этот промокод")
    return found[0]["percent"]


def discounted(price, percent):
    return max(1, round(price * (100 - percent) / 100))


# ---------------------------------------------------------------- заказы
async def order_product(user_id, username, product_id, note="", code=""):
    product = PRODUCTS.get(product_id)
    if not product:
        raise ShopError("Такого товара нет")
    code = (code or "").strip().upper()
    # повторное нажатие не плодит одинаковые неоплаченные заказы
    same = await db.rows(
        "SELECT * FROM orders WHERE user_id=? AND product=? AND paid=0 AND status='priced' AND COALESCE(promo,'')=?",
        user_id, product_id, code)
    if same:
        return same[0], False
    percent = await promo(code, user_id) if code else 0
    count = await db.rows("SELECT COUNT(*) AS n FROM orders WHERE user_id=? AND paid=0 AND status IN ('new','priced')",
                          user_id)
    if count[0]["n"] >= OPEN_LIMIT:
        raise ShopError("Сначала оплатите или отмените прошлые заказы")
    category = next(c["name"] for c in CATALOG["categories"] if c["id"] == product["cat"])
    oid = await db.create(user_id, username, product["cat"], f"{product['name']} ({category})\n{note[:1500]}".strip(),
                          "по каталогу", product["days"])
    usdt = f"{max(0.01, float(product['usdt']) * (100 - percent) / 100):.2f}"
    await db.run(
        "UPDATE orders SET status='priced', product=?, price_stars=?, price_uah=?, price_usdt=?, promo=? WHERE id=?",
        product_id, discounted(product["stars"], percent), discounted(product["uah"], percent), usdt, code or None, oid)
    return await db.order(oid), True


async def count_promo(order):
    if order["promo"]:
        await db.run("UPDATE promos SET uses=uses-1 WHERE code=? AND uses>0", order["promo"])


# ---------------------------------------------------------------- баланс
async def balance(user_id):
    found = await db.rows("SELECT stars FROM balances WHERE user_id=?", user_id)
    return found[0]["stars"] if found else 0


async def add_balance(user_id, stars):
    if not await db.run("UPDATE balances SET stars=stars+? WHERE user_id=?", stars, user_id):
        await db.run("INSERT INTO balances (user_id, stars) VALUES (?,?)", user_id, stars)


async def top_up(user_id, stars, charge_id):
    """Зачисляет оплату один раз: charge_id уникален."""
    try:
        await db.run("INSERT INTO topups (charge_id, user_id, stars, at) VALUES (?,?,?,?)",
                     charge_id, user_id, stars, int(time.time()))
    except Exception:
        if await db.rows("SELECT charge_id FROM topups WHERE charge_id=?", charge_id):
            return False
        raise
    await add_balance(user_id, stars)
    return True


async def pay_from_balance(order):
    """Списывает звёзды и отмечает заказ оплаченным. Без двойного списания."""
    price = order["price_stars"]
    if order["paid"] or not price or order["status"] != "priced":
        raise ShopError("Этот заказ сейчас нельзя оплатить")
    if not await db.run("UPDATE balances SET stars=stars-? WHERE user_id=? AND stars>=?", price, order["user_id"], price):
        raise ShopError("На балансе не хватает звёзд")
    if not await db.run("UPDATE orders SET paid=1, paid_by='баланс', status='work' WHERE id=? AND paid=0 AND status='priced'",
                        order["id"]):
        await add_balance(order["user_id"], price)
        raise ShopError("Этот заказ уже оплачен")
    await count_promo(order)


def stars_payable(order):
    return bool(order and order["price_stars"] and not order["paid"] and order["status"] == "priced")


async def stars_link(bot, order):
    return await bot.create_invoice_link(
        title=f"Заказ №{order['id']}", description=order["task"][:200] or "Starlify Forge",
        payload=f"order:{order['id']}", currency="XTR",
        prices=[LabeledPrice(label="Заказ", amount=order["price_stars"])])


async def topup_link(bot, stars):
    if not 1 <= stars <= 10000:
        raise ShopError("Сумма от 1 до 10000 звёзд")
    return await bot.create_invoice_link(
        title="Пополнение баланса", description=f"{stars} звёзд на баланс Starlify Forge",
        payload=f"top:{stars}", currency="XTR", prices=[LabeledPrice(label="Баланс", amount=stars)])


async def refund(bot, order):
    """Возврат при отклонении оплаченного заказа. Возвращает текст для обеих сторон."""
    if not order["paid"]:
        return ""
    if order["paid_by"] == "баланс":
        await add_balance(order["user_id"], order["price_stars"])
        return f"{order['price_stars']} звёзд вернулись на баланс."
    if order["paid_by"] == "звёзды" and order["charge_id"]:
        try:
            await bot.refund_star_payment(user_id=order["user_id"], telegram_payment_charge_id=order["charge_id"])
            return "Звёзды возвращены."
        except Exception:
            log.exception("Возврат по заказу %s", order["id"])
            return "Автоматический возврат звёзд не прошёл, верните вручную."
    return "Деньги нужно вернуть вручную."
