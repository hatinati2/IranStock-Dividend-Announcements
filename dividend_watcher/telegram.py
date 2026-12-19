from __future__ import annotations

import json
import requests

MAX_PHOTOS_PER_ALBUM = 10


class TelegramDeliveryError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, bot_token: str, channel_id: str, *, session: requests.Session | None = None):
        self.bot_token = bot_token.strip()
        self.channel_id = channel_id.strip()
        self.session = session or requests.Session()
        if not self.bot_token or not self.channel_id:
            raise ValueError("Telegram bot token and channel ID are required")

    def _post(self, method: str, *, data=None, files=None) -> dict:
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        try:
            response = self.session.post(url, data=data, files=files, timeout=(15, 90))
        except requests.RequestException as exc:
            # requests exceptions include the full Bot API URL, which contains
            # the secret token. Never propagate or log that URL.
            raise TelegramDeliveryError(
                f"Unable to connect to Telegram Bot API ({type(exc).__name__})"
            ) from None
        try:
            payload = response.json()
        except ValueError as exc:
            raise TelegramDeliveryError(f"Telegram returned non-JSON HTTP {response.status_code}") from exc
        if not response.ok or not isinstance(payload, dict) or not payload.get("ok"):
            description = payload.get("description", "Unknown Telegram error") if isinstance(payload, dict) else "Invalid Telegram response"
            raise TelegramDeliveryError(f"Telegram {response.status_code}: {description}")
        return payload

    def send_text(self, text: str) -> None:
        self._post("sendMessage", data={"chat_id": self.channel_id, "text": text[:3900]})

    def send_images(self, images: list[bytes], caption: str) -> None:
        if not images:
            raise ValueError("At least one image is required")
        chunks = [
            images[index:index + MAX_PHOTOS_PER_ALBUM]
            for index in range(0, len(images), MAX_PHOTOS_PER_ALBUM)
        ]
        for chunk_index, chunk in enumerate(chunks):
            group_caption = caption if chunk_index == 0 else f"ادامه تصاویر اطلاعیه ({chunk_index + 1} از {len(chunks)})"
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
                files[key] = (f"page-{chunk_index * MAX_PHOTOS_PER_ALBUM + index + 1}.jpg", image, "image/jpeg")

            self._post(
                "sendMediaGroup",
                data={
                    "chat_id": self.channel_id,
                    "media": json.dumps(media, ensure_ascii=False),
                },
                files=files,
            )
