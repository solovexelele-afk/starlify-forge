"""Мини-приложение магазина: статика и API. Кто пользователь, решает только подпись initData."""
import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiogram import Bot
from aiohttp import web

import config
import db
import pay
import shop
from handlers import KINDS, STATUS, admin_kb, card, client_kb, mark_paid, notify, notify_admins

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "app"
MAX_AGE = 86400
_hits = {}


def user_from_init(init):
    """Пользователь из initData или None, если подпись неверна или старше суток."""
    try:
        data = dict(parse_qsl(init, strict_parsing=True))
        received = data.pop("hash")
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), received):
            return None
        if time.time() - int(data["auth_date"]) > MAX_AGE:
            return None
        return json.loads(data["user"])
    except (ValueError, KeyError, TypeError):
        return None


def too_often(user_id, limit=40, window=60):
    now = time.time()
    recent = [t for t in _hits.get(user_id, []) if now - t < window]
    _hits[user_id] = recent + [now]
    return len(recent) >= limit


def view(order):
    open_ = not order["paid"] and order["status"] == "priced"
    return {"id": order["id"], "title": order["task"].split("\n")[0][:80], "kind": KINDS[order["kind"]],
            "status": STATUS[order["status"]], "paid": bool(order["paid"]), "stars": order["price_stars"],
            "uah": order["price_uah"], "usdt": order["price_usdt"],
            "pay": {"stars": open_ and bool(order["price_stars"]), "balance": open_ and bool(order["price_stars"]),
                    "card": open_ and bool(config.CARD_NUMBER),
                    "starlify": open_ and bool(config.PAY_KEY and order["price_usdt"])},
            "cancel": not order["paid"] and order["status"] in ("new", "priced")}


async def api(request: web.Request):
    bot: Bot = request.app["bot"]
    try:
        body = await request.json()
        user = user_from_init(str(body.get("init", "")))
        if not user:
            return web.json_response({"error": "Откройте магазин заново из бота"}, status=401)
        if too_often(user["id"]):
            return web.json_response({"error": "Слишком часто, подождите минуту"}, status=429)
        return web.json_response(await run(bot, user, request.match_info["action"], body))
    except shop.ShopError as error:
        return web.json_response({"error": str(error)}, status=400)
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"error": "Неверный запрос"}, status=400)
    except Exception:
        log.exception("API %s", request.path)
        return web.json_response({"error": "Не получилось, попробуйте ещё раз"}, status=500)


async def run(bot, user, action, body):
    uid = user["id"]
    if action == "state":
        orders = await db.rows("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 20", uid)
        return {"catalog": shop.CATALOG, "balance": await shop.balance(uid), "orders": [view(o) for o in orders],
                "user": {"id": uid, "name": user.get("first_name", "")},
                "links": {"reviews": config.REVIEWS_URL, "chat": config.CHAT_URL},
                "methods": {"stars": True, "starlify": bool(config.PAY_KEY), "card": bool(config.CARD_NUMBER),
                            "balance": True}}
    if action == "promo":
        return {"percent": await shop.promo(str(body.get("code", "")), uid)}
    if action == "buy":
        name = f"@{user['username']}" if user.get("username") else user.get("first_name", str(uid))
        order, created = await shop.order_product(uid, name, str(body.get("product", "")),
                                                  str(body.get("note", "")), str(body.get("code", "")))
        if created:
            await notify_admins(bot, "Новый заказ\n\n" + card(order, True), admin_kb(order))
        return {"order": view(order)}
    if action == "topup":
        return {"link": await shop.topup_link(bot, int(body.get("stars", 0)))}
    order = await db.order(int(body.get("order", 0)))
    if not order or order["user_id"] != uid:
        raise shop.ShopError("Заказ не найден")
    if action == "cancel":
        if not await db.run("UPDATE orders SET status='cancelled' WHERE id=? AND paid=0 AND status IN ('new','priced')",
                            order["id"]):
            raise shop.ShopError("Этот заказ уже не отменить")
        await notify_admins(bot, f"Клиент отменил заказ №{order['id']}")
        return {"ok": True}
    method = str(body.get("method", ""))
    if action != "pay" or not view(order)["pay"].get(method):
        raise shop.ShopError("Эта оплата сейчас недоступна")
    if method == "stars":
        return {"invoice": await shop.stars_link(bot, order)}
    if method == "balance":
        await shop.pay_from_balance(order)
        order = await db.order(order["id"])
        await notify_admins(bot, f"Оплачено с баланса\n\n{card(order, True)}", admin_kb(order))
        return {"ok": True}
    if method == "card":      # реквизиты и приём квитанции идут в чате
        if not await notify(bot, uid, card(order) + "\n\nНажмите «Картой (грн)», переведите и пришлите квитанцию.",
                            client_kb(order)):
            raise shop.ShopError("Напишите боту /start и повторите")
        return {"chat": True}
    invoice = await pay.get(order["invoice_id"]) if order["invoice_id"] else None
    if invoice and invoice["status"] == "paid":
        await mark_paid(bot, order["id"], "Starlify Pay")
        return {"ok": True}
    if not invoice or invoice["status"] != "active":
        invoice = await pay.create(order["id"], order["price_usdt"])
        await db.run("UPDATE orders SET invoice_id=? WHERE id=?", invoice["invoice_id"], order["id"])
    return {"telegram": invoice["bot_url"]}


async def static(request: web.Request):
    name = request.match_info.get("name") or "index.html"
    if name not in ("index.html", "app.js", "style.css"):
        raise web.HTTPNotFound()
    return web.FileResponse(STATIC / name, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


def build(bot: Bot):
    app = web.Application(client_max_size=16 * 1024)
    app["bot"] = bot
    app.router.add_get("/", lambda _: web.Response(text="ok"))
    app.router.add_get("/app", static)
    app.router.add_get("/app/{name}", static)
    app.router.add_post("/api/{action}", api)
    return app
