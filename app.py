from __future__ import annotations

import logging
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import STATIC_DIR, get_settings
from telegram_bot import TelegramBotWorker
from weather_service import WeatherService

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

weather_service = WeatherService(settings)
bot_worker = TelegramBotWorker(settings)

app = FastAPI(title="Tarasivka Weather Mini App", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
async def on_startup() -> None:
    if settings.has_bot:
        if not settings.webapp_base_url.lower().startswith("https://"):
            logger.warning("WEBAPP_BASE_URL is not HTTPS. Telegram Mini Apps require HTTPS URLs.")
        bot_worker.start()
    else:
        logger.info("Bot worker disabled. Set TELEGRAM_BOT_TOKEN and WEBAPP_BASE_URL to enable it.")


@app.on_event("shutdown")
async def on_shutdown() -> None:
    bot_worker.stop()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(Path(STATIC_DIR) / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
async def api_config() -> dict[str, object]:
    return {
        "city": settings.city_name,
        "button_text": settings.button_text,
        "timezone": settings.timezone,
    }


@app.get("/api/weather")
async def api_weather(
    window: str = Query("next_4h", pattern="^(next_4h|next_8h|next_day|after_tomorrow)$")
) -> JSONResponse:
    try:
        payload = await weather_service.get_weather(window)
        return JSONResponse(payload)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Weather API failed: %s", exc)
        raise HTTPException(status_code=502, detail="Failed to build aggregated forecast") from exc


if __name__ == "__main__":
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)
