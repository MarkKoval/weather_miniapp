from __future__ import annotations

import json
import logging
import threading
from time import sleep
from typing import Any

import requests

from config import Settings

logger = logging.getLogger(__name__)


class TelegramBotWorker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._base_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0

    def start(self) -> None:
        if not self.settings.telegram_bot_token:
            logger.warning("Telegram bot token is missing, bot worker is disabled.")
            return
        if not self.settings.webapp_base_url:
            logger.warning("WEBAPP_BASE_URL is missing, bot worker is disabled.")
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="telegram-bot-worker")
        self._thread.start()
        logger.info("Telegram bot worker started")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        logger.info("Telegram bot worker stopped")

    def _run(self) -> None:
        self._set_basic_commands()
        while not self._stop_event.is_set():
            try:
                updates = self._api_request(
                    "getUpdates",
                    {
                        "timeout": 30,
                        "offset": self._offset,
                        "allowed_updates": ["message"],
                    },
                    timeout=35,
                )
                for update in updates.get("result", []):
                    self._offset = update["update_id"] + 1
                    self._handle_update(update)
            except Exception as exc:
                logger.exception("Telegram polling error: %s", exc)
                sleep(5)

    def _handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return

        if message.get("web_app_data"):
            self._send_launch_message(chat_id)
            return

        if text.startswith("/start"):
            self._configure_menu_button(chat_id)
            self._send_welcome_message(chat_id)
            return

        if text.startswith("/weather") or text == self.settings.button_text:
            self._configure_menu_button(chat_id)
            self._send_launch_message(chat_id)
            return

        if text:
            self._send_text(
                chat_id,
                "Use /start or tap the button below to open the weather app.",
                reply_markup=self._reply_keyboard(),
            )

    def _send_welcome_message(self, chat_id: int) -> None:
        self._send_text(
            chat_id,
            (
                "Tarasivka weather mini app is ready.\n\n"
                "Tap the button below, then hit ‘Give me fucking weather’ inside the mini app.\n"
                "You will get a merged forecast from multiple sources plus wind and temperature by altitude."
            ),
            reply_markup=self._reply_keyboard(),
        )

    def _send_launch_message(self, chat_id: int) -> None:
        self._send_text(
            chat_id,
            "Open the mini app and pick your timeframe: next 4h, next 8h, next day, or after tomorrow.",
            reply_markup=self._reply_keyboard(),
        )

    def _reply_keyboard(self) -> dict[str, Any]:
        return {
            "keyboard": [
                [
                    {
                        "text": self.settings.button_text,
                        "web_app": {"url": self.settings.webapp_url},
                    }
                ]
            ],
            "resize_keyboard": True,
            "is_persistent": True,
        }

    def _configure_menu_button(self, chat_id: int) -> None:
        payload = {
            "chat_id": chat_id,
            "menu_button": {
                "type": "web_app",
                "text": self.settings.button_text,
                "web_app": {"url": self.settings.webapp_url},
            },
        }
        self._api_request("setChatMenuButton", payload)

    def _set_basic_commands(self) -> None:
        payload = {
            "commands": [
                {"command": "start", "description": "Open the weather mini app"},
                {"command": "weather", "description": "Send the launch button"},
            ]
        }
        self._api_request("setMyCommands", payload)

    def _send_text(self, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        self._api_request("sendMessage", payload)

    def _api_request(self, method: str, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
        response = requests.post(
            f"{self._base_url}/{method}",
            json=payload,
            timeout=timeout,
        )
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            raise RuntimeError(f"Telegram API error on {method}: {json.dumps(result, ensure_ascii=False)}")
        return result
