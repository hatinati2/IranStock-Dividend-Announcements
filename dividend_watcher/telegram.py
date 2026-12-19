from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path

import requests

from .proxy import (
    TelegramProxyError,
    TelegramProxyManager,
    parse_telegram_proxy,
)

MAX_PHOTOS_PER_ALBUM = 10


class TelegramDeliveryError(RuntimeError):
    pass


class TelegramClient:
    """Telegram sender supporting Bot API proxies and MTProto MTProxy transport."""

    def __init__(
        self,
        bot_token: str,
        channel_id: str,
        *,
        telegram_proxy: str = "",
        api_id: str = "",
        api_hash: str = "",
        session: requests.Session | None = None,
    ):
        self.bot_token = bot_token.strip()
        self.channel_id = channel_id.strip()
        self.api_id = str(api_id or "").strip()
        self.api_hash = str(api_hash or "").strip()
        self.session = session or requests.Session()
        # Do not silently inherit proxy environment variables from another app.
        self.session.trust_env = False
        self._proxy_manager: TelegramProxyManager | None = None
        self._proxy_config = parse_telegram_proxy(telegram_proxy)
        self._proxies: dict[str, str] | None = None

        if not self.bot_token or not self.channel_id:
            raise ValueError("Telegram bot token and channel ID are required")

        kind = self._proxy_config["kind"]
        if kind == "mtproto":
            if not self.api_id or not self.api_hash:
                raise TelegramDeliveryError(
                    "برای MTProxy مستقیم، API ID و API Hash تلگرام لازم است."
                )
            try:
                int(self.api_id)
            except ValueError as exc:
                raise TelegramDeliveryError("API ID برای MTProxy باید عددی باشد.") from exc
        elif kind == "http":
            proxy_url = self._proxy_config["url"]
            self._proxies = {"http": proxy_url, "https": proxy_url}
        elif kind in {"singbox", "xray"}:
            data_dir = Path(os.environ.get(
                "DATA_DIR", "/opt/iranstock-dividend/data"
            )) / "telegram-proxy"
            self._proxy_manager = TelegramProxyManager(
                telegram_proxy, data_dir=data_dir
            )
            try:
                proxy_url = self._proxy_manager.start()
            except TelegramProxyError as exc:
                self._proxy_manager.close()
                raise TelegramDeliveryError(str(exc)) from None
            if proxy_url:
                self._proxies = {"http": proxy_url, "https": proxy_url}
        elif kind != "direct":
            raise TelegramDeliveryError("روش اتصال پراکسی تلگرام پشتیبانی نمی‌شود.")

    def _post(self, method: str, *, data=None, files=None) -> dict:
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        try:
            response = self.session.post(
                url,
                data=data,
                files=files,
                proxies=self._proxies,
                timeout=(15, 90),
            )
        except requests.RequestException as exc:
            # requests exceptions include the full Bot API URL, which contains
            # the secret token. Never propagate or log that URL.
            raise TelegramDeliveryError(
                f"Unable to connect to Telegram Bot API ({type(exc).__name__})"
            ) from None
        try:
            payload = response.json()
        except ValueError as exc:
            raise TelegramDeliveryError(
                f"Telegram returned non-JSON HTTP {response.status_code}"
            ) from exc
        if not response.ok or not isinstance(payload, dict) or not payload.get("ok"):
            description = (
                payload.get("description", "Unknown Telegram error")
                if isinstance(payload, dict)
                else "Invalid Telegram response"
            )
            safe_description = str(description).replace(self.bot_token, "[redacted]")[:500]
            raise TelegramDeliveryError(
                f"Telegram {response.status_code}: {safe_description}"
            )
        return payload

    def _run_mtproto(self, operation) -> None:
        proxy = self._proxy_config
        try:
            from telethon import TelegramClient as TelethonClient, connection
            from telethon.sessions import StringSession
        except ImportError as exc:
            raise TelegramDeliveryError(
                "برای MTProxy به کتابخانه Telethon نیاز است؛ وابستگی‌های پنل را به‌روزرسانی کن."
            ) from exc

        connection_class = connection.ConnectionTcpMTProxyRandomizedIntermediate
        secret = proxy["secret"]
        if secret.startswith("ee"):
            try:
                import TelethonFakeTLS
                connection_class = TelethonFakeTLS.ConnectionTcpMTProxyFakeTLS
                secret = secret[2:]
            except ImportError as exc:
                raise TelegramDeliveryError(
                    "برای MTProxy با FakeTLS، بسته TelethonFakeTLS نصب نیست."
                ) from exc

        async def run():
            client = TelethonClient(
                StringSession(),
                int(self.api_id),
                self.api_hash,
                connection=connection_class,
                proxy=(proxy["server"], int(proxy["port"]), secret),
                timeout=25,
                request_retries=1,
                connection_retries=1,
            )
            try:
                await client.start(bot_token=self.bot_token)
                await operation(client)
            finally:
                await client.disconnect()

        try:
            asyncio.run(run())
        except TelegramDeliveryError:
            raise
        except Exception as exc:
            detail = str(exc).replace(self.bot_token, "[redacted]")[:500]
            suffix = f": {detail}" if detail else ""
            raise TelegramDeliveryError(
                f"MTProto delivery failed ({type(exc).__name__}){suffix}"
            ) from None

    def send_text(self, text: str) -> None:
        if self._proxy_config["kind"] == "mtproto":
            async def operation(client):
                await client.send_message(self.channel_id, text[:3900])
            self._run_mtproto(operation)
            return
        self._post(
            "sendMessage",
            data={"chat_id": self.channel_id, "text": text[:3900]},
        )

    def _send_mtproto_images(self, images: list[bytes], caption: str) -> None:
        async def operation(client):
            for chunk_index in range(0, len(images), MAX_PHOTOS_PER_ALBUM):
                chunk = images[chunk_index:chunk_index + MAX_PHOTOS_PER_ALBUM]
                group_number = chunk_index // MAX_PHOTOS_PER_ALBUM
                group_caption = (
                    caption
                    if group_number == 0
                    else f"ادامه تصاویر اطلاعیه ({group_number + 1} از "
                         f"{(len(images) + MAX_PHOTOS_PER_ALBUM - 1) // MAX_PHOTOS_PER_ALBUM})"
                )
                streams = []
                try:
                    for index, image in enumerate(chunk):
                        stream = io.BytesIO(image)
                        stream.name = f"page-{chunk_index + index + 1}.jpg"
                        streams.append(stream)
                    if len(streams) == 1:
                        await client.send_file(
                            self.channel_id,
                            streams[0],
                            caption=group_caption[:1000],
                            force_document=False,
                        )
                    else:
                        captions = [group_caption[:1000]] + [""] * (len(streams) - 1)
                        await client.send_file(
                            self.channel_id,
                            streams,
                            caption=captions,
                            force_document=False,
                        )
                finally:
                    for stream in streams:
                        stream.close()

        self._run_mtproto(operation)

    def send_images(self, images: list[bytes], caption: str) -> None:
        if not images:
            raise ValueError("At least one image is required")
        if self._proxy_config["kind"] == "mtproto":
            self._send_mtproto_images(images, caption)
            return

        chunks = [
            images[index:index + MAX_PHOTOS_PER_ALBUM]
            for index in range(0, len(images), MAX_PHOTOS_PER_ALBUM)
        ]
        for chunk_index, chunk in enumerate(chunks):
            group_caption = (
                caption if chunk_index == 0
                else f"ادامه تصاویر اطلاعیه ({chunk_index + 1} از {len(chunks)})"
            )
            if len(chunk) == 1:
                self._post(
                    "sendPhoto",
                    data={"chat_id": self.channel_id, "caption": group_caption[:1000]},
                    files={"photo": (f"page-{chunk_index + 1}.jpg", chunk[0], "image/jpeg")},
                )
                continue

            media = []
            files = {}
            for index, image in enumerate(chunk):
                key = f"photo{index}"
                item = {"type": "photo", "media": f"attach://{key}"}
                if index == 0:
                    item["caption"] = group_caption[:1000]
                media.append(item)
                files[key] = (
                    f"page-{chunk_index * MAX_PHOTOS_PER_ALBUM + index + 1}.jpg",
                    image,
                    "image/jpeg",
                )

            self._post(
                "sendMediaGroup",
                data={
                    "chat_id": self.channel_id,
                    "media": json.dumps(media, ensure_ascii=False),
                },
                files=files,
            )

    def close(self) -> None:
        if self._proxy_manager is not None:
            self._proxy_manager.close()
            self._proxy_manager = None
        self.session.close()
