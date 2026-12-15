import json
from dataclasses import dataclass
from http.client import HTTPException
from secrets import token_hex
from socket import gaierror
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .models import Publication
from .notifications import TelegramMessage


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class DeliveryResult:
    status: Publication.Status
    message_id: int | None = None
    error_code: int | None = None
    retry_after: int = 0
    not_sent: bool = False
    media_rejected: bool = False


class TelegramBot:
    def __init__(self, token):
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def _request(self, method, payload, *, photo=None):
        if photo is None:
            data = json.dumps(payload).encode()
            content_type = "application/json"
        else:
            boundary = token_hex(24)
            parts = []
            for key, value in payload.items():
                if isinstance(value, dict):
                    value = json.dumps(value)
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
            parts.extend([
                (f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="offer.jpg"\r\n'
                 'Content-Type: image/jpeg\r\n\r\n').encode(),
                photo,
                f"\r\n--{boundary}--\r\n".encode(),
            ])
            data = b"".join(parts)
            content_type = f"multipart/form-data; boundary={boundary}"
        request = Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=data,
            headers={"Content-Type": content_type},
            method="POST",
        )
        try:
            try:
                response = self.opener.open(request, timeout=payload.get("timeout", 0) + 10)
            except HTTPError as error:
                response = error
            with response:
                maximum = 2 * 1024 * 1024 if method == "getUpdates" else 256 * 1024
                body = json.loads(response.read(maximum))
                if isinstance(body, dict):
                    return response.code, body
        except URLError as error:
            if isinstance(error.reason, gaierror):
                return None, None
        except (OSError, ValueError, HTTPException):
            pass
        return None, {}

    @staticmethod
    def _html(chat_id, message):
        payload = {"chat_id": chat_id, "parse_mode": "HTML"}
        if message.buttons:
            split = message.offer_button_count
            rows = (message.buttons[:split], message.buttons[split:])
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": label, "url": url} for label, url in row] for row in rows if row],
            }
        return payload

    def send(self, chat_id, text):
        payload = self._html(chat_id, text) if isinstance(text, TelegramMessage) else {"chat_id": chat_id}
        payload.update(text=text.text if isinstance(text, TelegramMessage) else text,
                       link_preview_options={"is_disabled": True})
        return self._delivery_result(*self._request("sendMessage", payload))

    def send_photo(self, chat_id, message, photo):
        payload = self._html(chat_id, message)
        payload["caption"] = message.caption
        return self._delivery_result(*self._request("sendPhoto", payload, photo=photo), photo=True)

    @staticmethod
    def _delivery_result(code, body, *, photo=False):
        if body is None:
            return DeliveryResult(Publication.Status.FAILED, not_sent=True)
        result = body.get("result")
        if code == 200 and body.get("ok") is True and isinstance(result, dict):
            message_id = result.get("message_id")
            if type(message_id) is int and message_id > 0:
                return DeliveryResult(Publication.Status.SENT, message_id=message_id)
        if (
            code is not None
            and 400 <= code < 500
            and code != 408
            and body.get("ok") is False
            and body.get("error_code") == code
        ):
            parameters = body.get("parameters")
            delay = parameters.get("retry_after") if isinstance(parameters, dict) else None
            retry_after = 0
            if code == 429:
                retry_after = delay if type(delay) is int and 0 < delay <= 2**31 - 1 else 60
            return DeliveryResult(
                Publication.Status.FAILED, error_code=code, retry_after=retry_after,
                media_rejected=photo and code == 400 and body.get("description") in (
                    "Bad Request: PHOTO_INVALID_DIMENSIONS", "Bad Request: IMAGE_PROCESS_FAILED",
                    "Bad Request: PHOTO_EXT_INVALID", "Bad Request: image_process_failed",
                ),
            )
        return DeliveryResult(Publication.Status.UNCERTAIN, error_code=code)

    def started_chats(self):
        code, body = self._request("getUpdates", {"allowed_updates": ["message"], "timeout": 0})
        body = body or {}
        updates = body.get("result")
        if code != 200 or body.get("ok") is not True or not isinstance(updates, list):
            raise ValueError("Could not read bot updates. Check the token and disable any webhook.")
        chats = set()
        for update in updates:
            message = update.get("message", {})
            chat = message.get("chat", {})
            chat_id = chat.get("id")
            if message.get("text") == "/start" and chat.get("type") == "private":
                if type(chat_id) is int and chat_id > 0:
                    chats.add(chat_id)
        return chats


    def get_updates(self, offset):
        payload = {"allowed_updates": ["message"], "timeout": 20, "limit": 25}
        if offset is not None:
            payload["offset"] = offset
        status, body = self._request("getUpdates", payload)
        body = body or {}
        updates = body.get("result")
        if status == 200 and body.get("ok") is True and isinstance(updates, list):
            if all(isinstance(item, dict) and type(item.get("update_id")) is int for item in updates):
                return updates, 0, None
        parameters = body.get("parameters")
        delay = parameters.get("retry_after") if isinstance(parameters, dict) else None
        delay = delay if type(delay) is int and 0 < delay <= 2**31 - 1 else 15
        return [], delay, status or "network"

    def identity(self):
        code, body = self._request("getMe", {})
        body = body or {}
        result = body.get("result")
        if code == 200 and body.get("ok") is True and isinstance(result, dict):
            if type(result.get("id")) is int and isinstance(result.get("username"), str):
                return result["id"], result["username"]
        return None

    def sync_private_commands(self, commands):
        scope = {"scope": {"type": "all_private_chats"}}
        expected = [{"command": name, "description": description} for name, description in commands]

        def can_verify():
            code, body = self._request("getMyCommands", scope)
            if code == 200 and body and body.get("ok") is True and isinstance(body.get("result"), list):
                return body.get("result") == expected
            return None

        matches = can_verify()
        if matches is not False:
            return matches is True
        code, body = self._request("setMyCommands", {**scope, "commands": expected})
        return bool(code == 200 and body and body.get("ok") is True and body.get("result") is True and can_verify())
