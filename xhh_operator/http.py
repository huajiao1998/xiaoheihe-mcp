import asyncio
import time
from urllib.parse import urlsplit

import httpx

from .errors import AuthError, OperatorError, ProtocolError
from .signing import signed_params

API_BASE = "https://api.xiaoheihe.cn"
WEB_BASE = "https://www.xiaoheihe.cn"


class HeyboxAPI:
    """串行限速、失败即停；写请求永不自动重试。"""

    def __init__(self, cookies=(), *, transport=None, interval=0.6):
        jar = httpx.Cookies()
        for cookie in cookies:
            domain = cookie.get("domain", ".xiaoheihe.cn")
            if domain.lstrip(".") not in ("xiaoheihe.cn", "api.xiaoheihe.cn", "www.xiaoheihe.cn"):
                continue
            jar.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        self.client = httpx.AsyncClient(
            cookies=jar,
            transport=transport,
            timeout=25,
            follow_redirects=False,
            headers={
                "User-Agent": "Mozilla/5.0 Chrome/140.0.0.0 Safari/537.36",
                "Origin": WEB_BASE,
                "Referer": WEB_BASE + "/",
                "Accept": "application/json",
            },
        )
        self.interval = interval
        self._last_request = 0.0
        self._lock = asyncio.Lock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    def cookies(self):
        return [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "secure": c.secure,
            }
            for c in self.client.cookies.jar
        ]

    async def request(
        self, path, *, params=None, form=None, signed=True, allow_status=(), extra=None
    ):
        parsed = urlsplit(path)
        if (
            parsed.scheme
            or parsed.netloc
            or parsed.query
            or not path.startswith("/")
            or path.startswith("//")
        ):
            raise ValueError("仅接受小黑盒 API 的绝对路径。")
        query = {
            "os_type": "web",
            "app": "heybox",
            "client_type": "web",
            "version": "999.0.4",
            "web_version": "3.0",
            "x_app": "heybox_website",
            "x_client_type": "web",
            "x_os_type": "Mac",
            **(params or {}),
        }
        # 2026-11-13：对照 dsh-xiaoheihe 补上网页端要求的三个识别参数。
        # 缺了 heybox_id / device_id，发帖接口会回 {"status":"failed","msg":"发布功能暂不可用"}。
        try:
            _heybox_id = self.client.cookies.get("heybox_id") or ""
        except Exception:
            _heybox_id = ""
        if _heybox_id:
            query.setdefault("heybox_id", _heybox_id)
        if not getattr(self, "_device_id", None):
            import secrets as _secrets

            self._device_id = _secrets.token_hex(16)
        query.setdefault("device_id", self._device_id)
        query.setdefault("device_info", "Chrome")
        method = "POST" if form is not None else "GET"
        async with self._lock:
            await asyncio.sleep(max(0, self.interval - (time.monotonic() - self._last_request)))
            if signed:
                query.update(signed_params(path))
            if extra:
                query.update(extra(query))
            # 2026-11-13：评论/发帖接口现在要求 _rnd（RND16），缺它会被回「功能暂不可用」。
            if path in (
                "/bbs/app/api/link/post",
                "/bbs/app/comment/create",
                "/bbs/app/link/comment/create",
            ) and "nonce" in query:
                try:
                    from .rnd16 import rnd16

                    query["_rnd"] = rnd16(path, int(query.get("_time", 0)), str(query["nonce"]))
                except Exception:
                    pass
            self._last_request = time.monotonic()
            try:
                response = await self.client.request(
                    method, API_BASE + path, params=query, data=form
                )
            except httpx.HTTPError:
                suffix = (
                    "写请求结果未知，请读取记录核实；不会自动重发。"
                    if form is not None
                    else "请稍后重试。"
                )
                raise OperatorError("连接小黑盒失败。" + suffix, "network", 6) from None
        import os

        if os.environ.get("XHH_DEBUG"):
            try:
                import json as _json

                with open("/tmp/xhh-debug.json", "w") as _f:
                    _json.dump(
                        {
                            "path": path,
                            "method": method,
                            "http_status": response.status_code,
                            "form_keys": sorted(form.keys()) if isinstance(form, dict) else None,
                            "form": {k: (str(v)[:200]) for k, v in form.items()} if isinstance(form, dict) else None,
                            "body": response.text[:6000],
                        },
                        _f,
                        ensure_ascii=False,
                    )
            except Exception:
                pass
        if response.status_code in (401, 403):
            raise AuthError()
        if response.status_code == 429:
            raise OperatorError("小黑盒限流，已停止请求。", "rate_limit", 4)
        if not response.is_success:
            raise OperatorError(f"小黑盒返回 HTTP {response.status_code}，已停止请求。")
        try:
            data = response.json()
        except ValueError:
            raise ProtocolError() from None
        if not isinstance(data, dict):
            raise ProtocolError()
        status = data.get("status")
        if status in allow_status or status == "ok":
            return data
        if status in ("relogin", "not_login", "need_login", "login_required", "need_google_check"):
            raise AuthError("认证失败或需要二次验证，请执行 xiaoheihe login --browser。")
        if status in ("show_captcha", "need_captcha"):
            raise OperatorError(
                "小黑盒要求验证码，请通过 xiaoheihe login --browser 完成验证。", "captcha", 4
            )
        # 暴露上游真实原因（截断超长段，避免回显会话材料）。
        upstream = str(data.get("msg") or "").strip()
        if len(upstream) > 300:
            upstream = upstream[:300] + "…"
        if upstream:
            raise OperatorError("小黑盒拒绝了操作：" + upstream)
        raise OperatorError("小黑盒拒绝了操作（上游未返回原因）。")
