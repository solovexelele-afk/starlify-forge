import os

from dotenv import load_dotenv

load_dotenv()


def env(name, default=""):
    return os.getenv(name, default).strip()


BOT_TOKEN = env("BOT_TOKEN")
ADMIN_IDS = {int(x) for x in env("ADMIN_IDS").replace(" ", "").split(",") if x.isdigit()}
CARD_NUMBER = env("CARD_NUMBER")
CARD_HOLDER = env("CARD_HOLDER")
CARD_BANK = env("CARD_BANK")
PAY_KEY = env("STARLIFY_PAY_KEY")
PAY_URL = env("STARLIFY_PAY_URL", "https://starlify.xyz").rstrip("/")
REVIEWS_URL = env("REVIEWS_URL", "https://t.me/StarlifyReviews")
CHAT_URL = env("REVIEWS_CHAT_URL", "https://t.me/starlifyreviewsgroup")
# адрес мини-приложения: на Render берётся сам
PUBLIC_URL = env("RENDER_EXTERNAL_URL").rstrip("/")
APP_URL = env("APP_URL") or (f"{PUBLIC_URL}/app" if PUBLIC_URL else "")
