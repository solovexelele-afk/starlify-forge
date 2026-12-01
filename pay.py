"""Starlify Pay: создать счёт и узнать его статус."""
import aiohttp

import config


async def _call(method, data):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.post(f"{config.PAY_URL}/pay/api/{method}", json=data,
                                headers={"Starlify-Pay-API-Token": config.PAY_KEY}) as response:
            body = await response.json(content_type=None)
    if not body.get("ok"):
        raise RuntimeError(f"Starlify Pay: {body.get('error')}")
    return body["result"]


async def create(order_id, amount):
    return await _call("createInvoice", {
        "amount": amount, "currency": "USDT", "description": f"Starlify Forge, заказ №{order_id}",
        "payload": str(order_id), "expires_in": 86400,
    })


async def get(invoice_id):
    return await _call("getInvoice", {"invoice_id": invoice_id})
