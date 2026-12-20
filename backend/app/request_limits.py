"""Bound request bodies before FastAPI parses JSON or form data."""
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

DEFAULT_LIMIT = 256 * 1024
PHOTO_LIMIT = 3 * 1024 * 1024  # 2 MiB photo plus base64 and equipment fields.


class RequestSizeLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        upload = scope["method"] == "POST" and scope["path"].rstrip("/") == "/api/v1/equipment"
        limit = PHOTO_LIMIT if upload else DEFAULT_LIMIT
        rejection = JSONResponse({
            "error_code": "request_too_large", "message": "請求內容超過大小限制", "details": None,
        }, status_code=413)
        length = Headers(scope=scope).get("content-length")
        if length is not None:
            try:
                if int(length) > limit:
                    return await rejection(scope, receive, send)
            except ValueError:
                return await JSONResponse({"error_code": "invalid_length"}, status_code=400)(scope, receive, send)

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                return await rejection(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body"):
                break

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
