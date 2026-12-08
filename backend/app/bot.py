import asyncio
import logging

import httpx

from app.config import get_settings

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("telegram-bot")


async def run() -> None:
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be configured before starting the bot.")
    web_app_url = settings.web_app_url
    if not web_app_url.startswith("https://"):
        raise RuntimeError("WEB_APP_URL must be a public HTTPS URL for Telegram Mini Apps.")
    base = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
    offset = 0
    async with httpx.AsyncClient(timeout=40) as client:
        while True:
            try:
                response = await client.get(f"{base}/getUpdates", params={"offset": offset, "timeout": 30, "allowed_updates": '["message"]'})
                response.raise_for_status()
                for update in response.json().get("result", []):
                    offset = max(offset, update["update_id"] + 1)
                    message = update.get("message", {})
                    text = message.get("text", "")
                    if not text.startswith("/start"):
                        continue
                    chat_id = message.get("chat", {}).get("id")
                    if not chat_id:
                        continue
                    await client.post(f"{base}/sendMessage", json={
                        "chat_id": chat_id,
                        "text": "Salom! Videoingizni YouTube Long yoki Shorts formatida tayyorlash uchun ilovani oching.",
                        "reply_markup": {"inline_keyboard": [[{"text": "🎬 AI Video Editor'ni ochish", "web_app": {"url": web_app_url}}]]},
                    })
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Telegram polling failed; retrying in five seconds")
                await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())

