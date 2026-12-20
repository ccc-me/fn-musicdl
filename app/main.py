"""FastAPI 应用工厂：注册 API、托管静态页面。"""
import os

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import api, paths
from .version import VERSION

GATEWAY_PREFIX = '/app/music-downloader'


class _NoCacheStaticFiles(StaticFiles):
    """升级后避免浏览器/网关继续使用旧版 HTML/JS/CSS。"""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        response.headers['X-App-Version'] = VERSION
        return response


class _GatewayPrefixMiddleware:
    """兼容统一网关保留前缀转发：/app/music-downloader/xxx -> /xxx。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get('type') in ('http', 'websocket'):
            path = scope.get('path', '')
            if path == GATEWAY_PREFIX:
                scope = dict(scope)
                scope['path'] = '/'
            elif path.startswith(GATEWAY_PREFIX + '/'):
                scope = dict(scope)
                scope['path'] = path[len(GATEWAY_PREFIX):]
        await self.app(scope, receive, send)


def create_app():
    paths.ensure_dirs()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    web_dir = os.path.join(root, 'web')

    app = FastAPI(title='音乐下载器', docs_url='/api/docs', openapi_url='/api/openapi.json')
    app.add_middleware(_GatewayPrefixMiddleware)

    @app.middleware('http')
    async def _no_cache_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith('/api'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    app.include_router(api.router)
    if os.path.isdir(web_dir):
        app.mount('/', _NoCacheStaticFiles(directory=web_dir, html=True), name='web')
    return app


app = create_app()
