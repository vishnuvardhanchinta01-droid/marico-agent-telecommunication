"""Keep-alive HTTPS for the live APIs: one connection per host per thread, so each turn
skips the TCP + TLS handshake (about 100-300 ms per call with plain urllib)."""
from __future__ import annotations

import http.client
import io
import threading
import urllib.error
from urllib.parse import urlsplit

_local = threading.local()


def _conn(host: str, timeout: float) -> http.client.HTTPSConnection:
    pool = getattr(_local, "pool", None)
    if pool is None:
        pool = _local.pool = {}
    c = pool.get(host)
    if c is None:
        c = pool[host] = http.client.HTTPSConnection(host, timeout=timeout)
    c.timeout = timeout
    if c.sock is not None:
        c.sock.settimeout(timeout)
    return c


def post(url: str, data: bytes, headers: dict, timeout: float = 30) -> bytes:
    """POST and return the body. HTTP errors raise urllib.error.HTTPError and network errors
    raise urllib.error.URLError, like urllib, so callers keep their retry logic."""
    u = urlsplit(url)
    path = u.path + (f"?{u.query}" if u.query else "")
    for attempt in range(2):                       # a stale kept-alive socket gets one retry
        c = _conn(u.netloc, timeout)
        try:
            c.request("POST", path, body=data, headers={**headers, "Connection": "keep-alive"})
            r = c.getresponse()
            body = r.read()
        except (http.client.RemoteDisconnected, http.client.CannotSendRequest,
                http.client.ResponseNotReady, BrokenPipeError, ConnectionResetError) as e:
            c.close()
            _local.pool.pop(u.netloc, None)
            if attempt == 0:
                continue
            raise urllib.error.URLError(e) from None
        except (OSError, http.client.HTTPException) as e:
            c.close()
            _local.pool.pop(u.netloc, None)
            if isinstance(e, TimeoutError):
                raise
            raise urllib.error.URLError(e) from None
        if r.status >= 400:
            raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, io.BytesIO(body))
        return body
    raise urllib.error.URLError("unreachable")
