"""解析 multipart 前限制总请求体，避免超限文件无限落入临时磁盘。"""
from starlette.responses import JSONResponse


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        upload = scope["path"].endswith(("/excel/import", "/assets/backup/import"))
        agent_chat = scope["path"].endswith("/api/agent/chat")
        shortcut_upload = scope["path"].endswith("/api/shortcut/bookkeep")
        if agent_chat:
            limit = 12 * 1024 * 1024
        elif shortcut_upload:
            limit = 6 * 1024 * 1024
        elif upload:
            limit = 5 * 1024 * 1024 + 64 * 1024
        else:
            limit = 256 * 1024
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            size += len(body)
            if size > limit:
                response = JSONResponse({"detail": "请求体超过大小限制"}, status_code=413)
                return await response(scope, receive, send)
            chunks.append(body)
            if not message.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)
