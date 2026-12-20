"""严格Host/来源边界，财务与认证响应禁止缓存；从不信任转发来源头。"""
from starlette.responses import JSONResponse

from . import read_access, shortcut_access


class RequestSecurityMiddleware:
    def __init__(self, app, config):
        self.app, self.config = app, config

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = scope['headers']
        hosts = [value.decode('latin1').lower() for name, value in headers if name == b'host']
        expected = self.config.authority
        allowed = {expected}
        if ':' not in expected:
            allowed.add(expected + (':443' if self.config.secure else ':80'))
        api = scope['path'].startswith('/api/')
        origin = next((value.decode('latin1') for name, value in headers if name == b'origin'), None)
        fetch_site = next((value.decode('latin1') for name, value in headers if name == b'sec-fetch-site'), None)

        async def protected(message):
            if message['type'] == 'http.response.start' and api:
                current = [(k,v) for k,v in message.get('headers', []) if k not in (b'cache-control',b'pragma',b'expires')]
                message['headers'] = current + [(b'cache-control',b'no-store'),(b'pragma',b'no-cache'),(b'expires',b'0')]
            await send(message)

        if len(hosts) != 1 or hosts[0] not in allowed:
            return await JSONResponse({'detail':'不允许的站点Host'}, status_code=403)(scope, receive, protected)
        if api and ((origin is not None and origin != self.config.origin) or fetch_site == 'cross-site'):
            return await JSONResponse({'detail':'拒绝跨源请求'}, status_code=403)(scope, receive, protected)
        if api and not scope['path'].startswith(read_access.API_PREFIX + '/') and any(
            read_access.is_read_authorization(value.decode('latin1'))
            for name, value in headers if name == b'authorization'
        ):
            return await JSONResponse({'detail': '只读令牌仅适用于 v1 查询'}, status_code=401)(scope, receive, protected)
        if api and not scope['path'].startswith(shortcut_access.API_PREFIX + '/') and any(
            shortcut_access.is_shortcut_authorization(value.decode('latin1'))
            for name, value in headers if name == b'authorization'
        ):
            return await JSONResponse({'detail': '快捷指令令牌仅适用于快捷指令接口'}, status_code=401)(scope, receive, protected)
        if scope['path'].startswith('/static/') and scope['path'].lower().endswith('.html'):
            return await JSONResponse({'detail':'页面请从根入口访问'},status_code=403)(scope,receive,protected)
        return await self.app(scope, receive, protected)
