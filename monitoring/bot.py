import json
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .models import Publication


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class DeliveryResult:
    status: Publication.Status
    message_id: int | None = None
    error_code: int | None = None
    retry_after: int = 0


class TelegramBot:
    def __init__(self, token):
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def _request(self, method, payload):
        request = Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            try:
                response = self.opener.open(request, timeout=10)
            except HTTPError as error:
                response = error
            with response:
                body = json.loads(response.read(256 * 1024))
                if isinstance(body, dict):
                    return response.code, body
        except (URLError, OSError, ValueError, HTTPException):
            pass
        return None, {}

    def send(self, chat_id, text):
        code, body = self._request(
            "sendMessage",
            {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}},
        )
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
                Publication.Status.FAILED, error_code=code, retry_after=retry_after
            )
        return DeliveryResult(Publication.Status.UNCERTAIN, error_code=code)

    def started_chats(self):
        code, body = self._request("getUpdates", {"allowed_updates": ["message"], "timeout": 0})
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
