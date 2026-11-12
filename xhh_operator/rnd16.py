"""小黑盒网页端 RND16 签名（`_rnd` 参数），2026-11-13 从 dsh-xiaoheihe 0.13.8 移植。

算法：AES-256-GCM
  key   = base64 解码的公开协议常量
  AAD   = "heybox-rnd:v16"
  IV    = 12 字节随机
  明文  = JSON([time, nonce, pathname])，pathname 末尾补 "/"
输出： "16:" + base64url(iv + 密文 + tag)

用于需要 `_rnd` 的写接口（评论 / 发帖）。key 是公开协议常量，不是用户凭据。
"""

from __future__ import annotations

import base64
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY = base64.b64decode("HFFSTsqmvG3uGxPNXDQW+1VARfqgG4nT6LS1PX7F8NQ=")
_AAD = b"heybox-rnd:v16"


def rnd16(api_path: str, timestamp: int, nonce: str, iv: bytes | None = None) -> str:
    """给小黑盒写接口算 _rnd。timestamp 是秒级整数，nonce 是 32 位大写十六进制。"""
    if not api_path.startswith("/") or any(c in api_path for c in " ?#\\"):
        raise ValueError("api_path 无效")
    if len(nonce) != 32:
        raise ValueError("nonce 需要 32 位")
    iv = iv or os.urandom(12)
    pathname = api_path if api_path.endswith("/") else api_path + "/"
    plaintext = json.dumps([str(timestamp), nonce, pathname]).encode("utf-8")
    sealed = AESGCM(_KEY).encrypt(iv, plaintext, _AAD)
    return "16:" + base64.urlsafe_b64encode(iv + sealed).decode("ascii").rstrip("=")


if __name__ == "__main__":  # 自检：能出串、长度像样
    out = rnd16("/bbs/app/api/link/post", 1794500000, "A" * 32)
    print("rnd16 ok:", out[:20] + "...", "len", len(out))
