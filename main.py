import asyncio
import logging
import os

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

import config
import db
import pay
import shop
import store
import webapp
from handlers import mark_paid, router

log = logging.getLogger("starforge")


async def watch_payments(bot: Bot):
    """Каждые 20 секунд проверяет неоплаченные счета Starlify Pay."""
    while True:
        try:
            for o in await db.rows(
                    "SELECT id, invoice_id FROM orders WHERE paid=0 AND invoice_id IS NOT NULL "
                    "AND status IN ('priced','work','done')"):
                try:
                    status = (await pay.get(o["invoice_id"]))["status"]
                    if status == "paid":
                        await mark_paid(bot, o["id"], "Starlify Pay")
                    elif status == "expired":
                        await db.run("UPDATE orders SET invoice_id=NULL WHERE id=? AND invoice_id=?",
                                     o["id"], o["invoice_id"])
                except Exception:
                    log.warning("Проверка счёта по заказу %s", o["id"], exc_info=True)
        except Exception:
            log.exception("Проверка счетов")
        await asyncio.sleep(20)


async def serve(bot: Bot):
    """Render ждёт открытый порт, а бесплатный сервис засыпает без запросов: отвечаем и будим себя."""
    app = webapp.build(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ["PORT"])).start()
    url = os.getenv("RENDER_EXTERNAL_URL", "")
    while True:
        await asyncio.sleep(600)
        if not url:
            continue
        try:
            async with aiohttp.ClientSession() as session:
                await session.get(url)
        except Exception:
            log.warning("Самопинг не прошёл", exc_info=True)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.BOT_TOKEN:
        raise SystemExit("Впиши BOT_TOKEN в .env")
    if not config.ADMIN_IDS:
        log.warning("ADMIN_IDS пуст: заявки некому получать. Узнай свой ID командой /id")
    await db.init()
    await shop.init()
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML", link_preview_is_disabled=True))
    dp = Dispatcher()
    dp.include_router(store.router)
    dp.include_router(router)
    await bot.set_my_commands([BotCommand(command="start", description="Меню"),
                               BotCommand(command="cancel", description="Отменить ввод")])
    if config.APP_URL:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Магазин", web_app=WebAppInfo(url=config.APP_URL)))
    tasks = [asyncio.create_task(watch_payments(bot))] if config.PAY_KEY else []
    if os.getenv("PORT"):
        tasks.append(asyncio.create_task(serve(bot)))
    try:
        await dp.start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
