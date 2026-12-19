"""Real CEX venue adapters (Binance / OKX / Bybit).

Every adapter talks to the real REST API with proper signing, but the
gate is paper/testnet-first: no venue may reach *live* money unless
`settings.cex.mode == "live"` AND `settings.cex.live_allowed` is explicitly
enabled AND that venue's live keys are present. Without credentials the
adapter stays locked (read-only observer), mirroring the MT5 adapter rule.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from core.config import settings
from core.log_scrub import scrub_secrets
from core.logging import get_logger


def _secret(slot: str, *, account_id: str = "", venue: str = "",
            field: str = "") -> str:
    """Resolve a secret slot from the vault, falling back to env (bootstrap).

    The vault (28.18) overrides env once a slot is written; until then a
    fresh install keeps working from env vars. Account-bound runtimes resolve
    only the selected account's slots, never a global credential. Values are
    never logged.
    """
    try:
        from core.secrets_vault import vault
        if account_id:
            from core.secrets_vault import account_slots
            return vault.resolve(account_slots("cex", account_id, venue)[field])
        return vault.resolve(slot)
    except Exception:  # noqa: BLE001
        return ""


log = get_logger("execution.cex")


def _resolve_v4(host: str, port: int):
    """Connect-address for ``host`` over IPv4 only.

    CEX API keys bind their IP allowlists as IPv4 addresses; a machine with
    working IPv6 (preferred by RFC 6724) would otherwise egress as IPv6 and be
    rejected by the venue despite a correct signature (OKX 403/1010). Filtering
    ``AF_INET`` keeps sport account/read probes matching the allowlisted IP.
    """
    addrs = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    if not addrs:
        raise OSError(f"no IPv4 address for {host}")
    return addrs[0][4]


class _V4HTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that forces the IPv4 address family."""

    def connect(self) -> None:
        sys.audit("http.client.connect", self, self.host, self.port)
        self.sock = socket.create_connection(
            _resolve_v4(self.host, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()
        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=server_hostname)


class _V4HTTPSHandler(urllib.request.HTTPSHandler):
    """URL opener handler that dispatches https through ``_V4HTTPSConnection``."""

    def https_open(self, req):  # noqa: ANN001, D401
        return self.do_open(_V4HTTPSConnection, req)


_V4_OPENER = urllib.request.build_opener(_V4HTTPSHandler())


def _find_curl() -> Optional[str]:
    """Prefer the real curl that ships with Windows 10+/ubuntu runners.

    urllib's TLS/browser signature is ban-listed by OKX's Cloudflare WAF
    ("error code: 1010"), while curl's signature passes -> 200 JSON.
    """
    for cand in (r"C:\Windows\System32\curl.exe",):
        if os.path.exists(cand):
            return cand
    return shutil.which("curl")


_CURL = _find_curl()


def _request_curl(url: str, method: str, headers: Dict[str, str],
                  data: Optional[bytes], timeout: int = 20) -> Dict[str, Any]:
    """HTTP via the real curl binary; returns a parsed JSON dict.

    HTTP-level replies (2xx JSON, or 4xx/5xx pages) are returned as data; only
    transport failures raise OSError so callers can fall back.
    """
    cmd = [_CURL, "-sS", "-4", "--max-time", str(timeout), "-X", method,
           "-w", "\n%{http_code}"]
    for key, val in headers.items():
        cmd += ["-H", f"{key}: {val}"]
    if data is not None:
        cmd += ["--data-binary", data.decode("utf-8")]
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout + 5, check=False)
    except subprocess.TimeoutExpired:
        # TimeoutExpired stringifies the full command line, including
        # credential headers; never let it propagate (2026-12-13 leak).
        raise OSError(f"curl timed out after {timeout + 5}s") from None
    code = 0
    body = (proc.stdout or "").rsplit("\n", 1)
    if len(body) == 2 and proc.returncode == 0:
        body, code_txt = body
        try:
            code = int(code_txt.strip())
        except ValueError:
            code = 0
    else:
        body = body[0] if body else ""
    if proc.returncode == 0 and code and 200 <= code < 300:
        return json.loads(body) if body.strip() else {}
    if code == 1010 or "error code: 1010" in body:
        detail = ("Cloudflare banned this HTTP-client signature (error code: "
                  "1010); the venue is reached with a newer client fingerprint")
    else:
        detail = (body or "").strip()[:300] or (proc.stderr or "").strip()[:300]
    if code:
        return {"error": scrub_secrets(f"HTTP {code}: {detail}")}
    raise OSError(scrub_secrets((proc.stderr or "").strip()[:300])
                  or f"curl exit {proc.returncode}")


class VenueLockedError(RuntimeError):
    """Raised when a venue would touch real money while the gate is off."""


# Canonical timeframe -> venue-native interval token.
_TF_INTERVAL = {
    "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
    "H1": "1h", "H4": "4h", "D1": "1d",
}
_TF_INTERVAL_OKX = {
    "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
    "H1": "1H", "H4": "4H", "D1": "1D",
}
_TF_INTERVAL_BYBIT = {
    "M1": "1", "M5": "5", "M15": "15", "M30": "30",
    "H1": "60", "H4": "240", "D1": "D",
}


def _truncate(decimals: int, value: float) -> str:
    return f"{value:.{decimals}f}"


def _okx_fee_cost_fraction(value: Any) -> Optional[float]:
    """One OKX maker/taker fee value as a cost fraction, or None.

    OKX sign convention: a NEGATIVE fee is the fee charged to the
    account, so the cost fraction is the magnitude -- the signed
    fee read on 2026-12-12 (OKX Demo activation) returned maker
    -0.0008 and taker -0.001, i.e. 0.08% maker / 0.10% taker
    charged. A positive value is already a magnitude and is kept
    as-is; either way the returned fraction is non-negative and
    the OKX sign never propagates past this boundary. This
    interpretation lives ONLY here, at the OKX adapter boundary:
    no other venue's fees are reinterpreted (Binance/Bybit do not
    implement ``fetch_trade_fee`` at all today, and a negative
    fee reaching the evaluator from any other source still
    refuses FEES_UNKNOWN there).

    Missing, empty, boolean, unparsable, or non-finite values are
    None -- unknown, never defaulted. A genuine zero (``0``,
    ``"0.0"``, ``"-0"``) is 0.0: known-zero, distinct from
    unknown.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return abs(out)


class VenueAdapter:
    """Shared contract for CEX venue adapters.

    Subclasses implement the HTTP details (paths + signing). The common
    logic here owns the hard gate: which mode is reachable and whether the
    adapter may send live orders.
    """

    name: str = "base"
    PAPER = "paper"
    TESTNET = "testnet"
    LIVE = "live"

    def __init__(self, mode: Optional[str] = None,
                 api_key: str = "", api_secret: str = "",
                 account_id: str = "") -> None:
        self._mode = mode or settings.cex.mode
        if self._mode not in (self.PAPER, self.TESTNET, self.LIVE):
            self._mode = self.PAPER
        self.account_id = str(account_id or "").strip()
        self._api_key = api_key or ""
        self._api_secret = api_secret or ""
        self._last_error: str = ""
        self._connected_at: Optional[float] = None

    def _scrub(self, text) -> str:
        """Redact this venue's own credentials (and generic secrets)."""
        return scrub_secrets(text, known_values=[
            self._api_key, self._api_secret,
            getattr(self, "_passphrase", "")])

    # -- Gate ----------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_paper_mode(self) -> bool:
        return self._mode == self.PAPER

    @property
    def live_armed(self) -> bool:
        """Live reachable only when the operator explicitly flips both flags."""
        return (
            self._mode == self.LIVE
            and settings.cex.live_allowed
            and bool(self._api_key and self._api_secret)
        )

    @property
    def testnet_armed(self) -> bool:
        return self._mode == self.TESTNET and bool(self._api_key)

    @property
    def locked(self) -> bool:
        """True when the adapter cannot send orders at all."""
        if self._mode == self.PAPER:
            return False
        if self._mode == self.TESTNET:
            return not bool(self._api_key)
        return not self.live_armed

    def _guard_order(self) -> None:
        """Refuse to touch real money while the live gate is off."""
        if self._mode == self.PAPER:
            return  # paper desk never touches a network
        if self._mode == self.TESTNET and self._api_key:
            return
        if self.live_armed:
            return
        self._last_error = ("CEX_LOCKED: venue orders denied "
                            "(mode=%s, live_allowed=%s, keys=%s)" % (
                                self._mode, settings.cex.live_allowed,
                                bool(self._api_key)))
        raise VenueLockedError(self._last_error)

    # -- HTTP ----------------------------------------------------------
    def _request(self, method: str, url: str,
                 body: Optional[Dict[str, Any]] = None,
                 headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        if _CURL:
            try:
                out = _request_curl(url, method, hdrs, data)
            except OSError as exc:
                log.warning(f"{self.name} curl transport failed, "
                            f"urllib fallback: {self._scrub(exc)}")
            else:
                if "error" in out:
                    self._last_error = self._scrub(
                        f"{self.name} {out['error']}")
                    log.warning(f"{self.name} request failed: {self._last_error}")
                    return {"error": self._last_error}
                return out
        return self._request_urllib(method, url, hdrs, data)

    def _request_urllib(self, method: str, url: str,
                        hdrs: Dict[str, str],
                        data: Optional[bytes]) -> Dict[str, Any]:
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with _V4_OPENER.open(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            self._last_error = self._scrub(
                f"{self.name} HTTP {exc.code}: "
                f"{exc.read().decode('utf-8', 'replace')[:300]}")
            log.warning(f"{self.name} request failed: {self._last_error}")
            return {"error": self._last_error}
        except Exception as exc:  # noqa: BLE001
            self._last_error = self._scrub(
                f"{self.name} transport error: {exc}")
            log.warning(f"{self.name} request failed: {self._last_error}")
            return {"error": self._last_error}

    # -- Public contract (implemented by subclasses) --------------------
    def health(self) -> Dict[str, Any]:
        return {
            "venue": self.name,
            "mode": self._mode,
            "locked": self.locked,
            "live_armed": self.live_armed,
            "testnet_armed": self.testnet_armed,
            "api_key_set": bool(self._api_key),
            "last_error": self._last_error,
        }

    def fetch_ticker(self, symbol: str) -> Dict[str, Any]:
        raise NotImplementedError

    def fetch_instruments(self) -> list:
        """Public instrument list (venue-native specs: id, base/quote,
        min/lot/tick sizes). The registry bind's discovery source:
        symbols are discovered from the exchange, never stored.
        Subclasses implement; the base refuses."""
        raise NotImplementedError

    def fetch_trade_fee(self, symbol: str) -> Dict[str, Any]:
        """Maker/taker fee tier for one instrument. Returns
        ``{"ok": True, "symbol", "maker", "taker"}`` or
        ``{"ok": False, "error", "symbol"}`` — a missing fee is
        unknown, never defaulted. Returned maker/taker are
        non-negative cost fractions: each subclass interprets its
        own venue's sign convention at its boundary, never the
        caller. Subclasses implement; the base refuses."""
        raise NotImplementedError

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300) -> list:
        """Public klines mapped to canonical Candle rows.

        Subclasses implement `_candles_from_rows`; this base owns the
        timeframe guard so counts stay bounded.
        """
        raise NotImplementedError

    @staticmethod
    def _mk_candles(symbol: str, timeframe: str, rows: list) -> list:
        from core.contracts import Candle
        out = []
        for row in rows:
            out.append(Candle(
                symbol=symbol, timeframe=timeframe,
                time=float(row[0]),
                open=float(row[1]), high=float(row[2]),
                low=float(row[3]), close=float(row[4]),
                volume=float(row[5]), tick_volume=0.0,
            ))
        return out

    def place_market_order(self, symbol: str, side: str, qty: float) -> Dict[str, Any]:
        raise NotImplementedError

    def close_market_position(self, symbol: str, side: str, qty: float,
                              client_order_id: str = "") -> Dict[str, Any]:
        raise NotImplementedError

    def query_order(self, symbol: str, *, order_id: str = "",
                    client_order_id: str = "") -> Dict[str, Any]:
        raise NotImplementedError

    def fetch_balances(self) -> Dict[str, Any]:
        raise NotImplementedError


class BinanceVenue(VenueAdapter):
    name = "binance"

    BASE_MAIN = "https://api.binance.com"
    BASE_TEST = "https://testnet.binance.vision"

    def __init__(self, mode: Optional[str] = None,
                 api_key: str = "", api_secret: str = "",
                 account_id: str = "") -> None:
        # Paper mirrors the production account for reads (balance seed):
        # it calls the production base and never places real orders
        # (guarded), while a testnet key does not exist on production --
        # resolving the testnet slot in paper mode 401s every balance
        # seed (2026-12-09). Only testnet mode uses testnet credentials.
        key_slot = ("cex.binance.testnet_key" if mode == self.TESTNET
                    else "cex.binance.api_key")
        secret_slot = ("cex.binance.testnet_secret" if mode == self.TESTNET
                       else "cex.binance.api_secret")
        key = api_key or _secret(key_slot, account_id=account_id,
                                 venue=self.name, field="api_key")
        secret = api_secret or _secret(secret_slot, account_id=account_id,
                                       venue=self.name, field="api_secret")
        super().__init__(mode=mode, api_key=key, api_secret=secret,
                         account_id=account_id)

    @property
    def _base(self) -> str:
        return self.BASE_TEST if self._mode == self.TESTNET else self.BASE_MAIN

    def _signed(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        ts = int(time.time() * 1000)
        values = dict(params or {})
        values["timestamp"] = ts
        query = urllib.parse.urlencode(values)
        sig = hmac.new(self._api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        return f"{self._base}{path}?{query}&signature={sig}"

    def _headers(self) -> Dict[str, str]:
        return {"X-MBX-APIKEY": self._api_key}

    def _interval(self, timeframe: str) -> str:
        return _TF_INTERVAL.get(timeframe, "15m")

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300) -> list:
        count = max(50, min(int(count), 1000))
        url = (f"{self._base}/api/v3/klines?symbol={symbol}"
               f"&interval={self._interval(timeframe)}&limit={count}")
        data = self._request("GET", url)
        if "error" in data or not isinstance(data, list):
            return []
        from core.contracts import Candle
        out = []
        for row in data:
            out.append(Candle(
                symbol=symbol, timeframe=timeframe,
                time=int(row[0]) / 1000.0,
                open=float(row[1]), high=float(row[2]),
                low=float(row[3]), close=float(row[4]),
                volume=float(row[5]), tick_volume=0.0,
            ))
        return out

    def fetch_ticker(self, symbol: str) -> Dict[str, Any]:
        url = f"{self._base}/api/v3/ticker/bookTicker?symbol={symbol}"
        data = self._request("GET", url)
        if "error" in data:
            return {"ok": False, "error": data["error"], "symbol": symbol}
        return {
            "ok": True, "symbol": symbol,
            "bid": float(data.get("bidPrice", 0.0)),
            "ask": float(data.get("askPrice", 0.0)),
        }

    def place_market_order(self, symbol: str, side: str, qty: float,
                           client_order_id: str = "") -> Dict[str, Any]:
        self._guard_order()
        body = {
            "symbol": symbol,
            "side": side.upper(),
            "type": "MARKET",
            "quantity": _truncate(6, qty),
        }
        if client_order_id:
            body["newClientOrderId"] = client_order_id
        url = self._signed("/api/v3/order")
        data = self._request("POST", url, body=body, headers=self._headers())
        if "error" in data:
            return {"ok": False, "error": data["error"], "symbol": symbol}
        return {
            "ok": True, "order_id": str(data.get("orderId", "")),
            "symbol": symbol, "side": side,
            "filled": float(data.get("executedQty", 0.0)),
            "price": float(data.get("cummulativeQuoteQty", 0.0)) / max(
                1e-12, float(data.get("executedQty", 0.0))),
            "status": str(data.get("status", "")),
        }

    def close_market_position(self, symbol: str, side: str, qty: float,
                              client_order_id: str = "") -> Dict[str, Any]:
        return self.place_market_order(symbol, "SELL" if side.lower() == "buy" else "BUY",
                                       qty, client_order_id=client_order_id)

    def query_order(self, symbol: str, *, order_id: str = "",
                    client_order_id: str = "") -> Dict[str, Any]:
        params: Dict[str, Any] = {"symbol": symbol}
        if order_id:
            params["orderId"] = order_id
        elif client_order_id:
            params["origClientOrderId"] = client_order_id
        else:
            return {"ok": False, "error": "order_id or client_order_id is required"}
        data = self._request("GET", self._signed("/api/v3/order", params),
                             headers=self._headers())
        if "error" in data:
            return {"ok": False, "error": data["error"]}
        status = {
            "NEW": "submitted",
            "PARTIALLY_FILLED": "partial",
            "FILLED": "filled",
            "CANCELED": "cancelled",
            "REJECTED": "rejected",
            "EXPIRED": "expired",
            "EXPIRED_IN_MATCH": "expired",
        }.get(str(data.get("status", "")).upper(), "unknown")
        filled = float(data.get("executedQty", 0.0) or 0.0)
        quote = float(data.get("cummulativeQuoteQty", 0.0) or 0.0)
        return {
            "ok": True,
            "order_id": str(data.get("orderId", order_id)),
            "client_order_id": str(data.get("clientOrderId", client_order_id)),
            "status": status,
            "filled": filled,
            "price": quote / filled if filled > 0 else 0.0,
        }

    def fetch_balances(self) -> Dict[str, Any]:
        url = self._signed("/api/v3/account")
        data = self._request("GET", url, headers=self._headers())
        if "error" in data:
            return {"ok": False, "error": data["error"]}
        items = {}
        for row in data.get("balances", []):
            free = float(row.get("free", 0.0)) or 0.0
            locked = float(row.get("locked", 0.0)) or 0.0
            if free or locked:
                items[row.get("asset", "")] = {"free": free, "locked": locked}
        return {"ok": True, "balances": items}


def _okx_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class OKXVenue(VenueAdapter):
    name = "okx"

    BASE_MAIN = "https://www.okx.com"

    def __init__(self, mode: Optional[str] = None,
                 api_key: str = "", api_secret: str = "", passphrase: str = "",
                 account_id: str = "") -> None:
        _demo = str(mode or "").lower() == self.TESTNET
        if _demo:
            # TESTNET uses ONLY the dedicated demo slot; never fall back to live
            # credentials (that would send x-simulated-trading:1 with live keys).
            key = api_key or _secret("cex.okx.demo_api_key", account_id=account_id,
                                     venue=self.name, field="api_key")
            secret = api_secret or _secret(
                "cex.okx.demo_api_secret", account_id=account_id,
                venue=self.name, field="api_secret")
            super().__init__(mode=mode, api_key=key, api_secret=secret,
                             account_id=account_id)
            self._passphrase = passphrase or _secret(
                "cex.okx.demo_passphrase", account_id=account_id,
                venue=self.name, field="passphrase")
            return
        key = api_key or _secret("cex.okx.api_key", account_id=account_id,
                                 venue=self.name, field="api_key")
        secret = api_secret or _secret(
            "cex.okx.api_secret", account_id=account_id, venue=self.name,
            field="api_secret")
        super().__init__(mode=mode, api_key=key, api_secret=secret,
                         account_id=account_id)
        self._passphrase = passphrase or _secret(
            "cex.okx.passphrase", account_id=account_id, venue=self.name,
            field="passphrase")

    @property
    def _base(self) -> str:
        return self.BASE_MAIN

    def fetch_instruments(self) -> list:
        """Public spot instrument list (no keys needed).

        GET /api/v5/public/instruments?instType=SPOT — the discovery
        source for the registry bind. Returns a list of ``{instId,
        baseCcy, quoteCcy, minSz, tickSz, lotSz}``; ``[]`` on any error
        (fail-closed: the bound engine idles, it never invents a
        symbol)."""
        data = self._request(
            "GET", f"{self._base}/api/v5/public/instruments?instType=SPOT")
        if "error" in data or data.get("code") != "0":
            return []
        out = []
        for row in data.get("data") or []:
            if not isinstance(row, dict) or not row.get("instId"):
                continue
            out.append({
                "instId": str(row["instId"]),
                "baseCcy": row.get("baseCcy"),
                "quoteCcy": row.get("quoteCcy"),
                "minSz": row.get("minSz"),
                "tickSz": row.get("tickSz"),
                "lotSz": row.get("lotSz"),
            })
        return out

    def fetch_trade_fee(self, symbol: str) -> Dict[str, Any]:
        """Maker/taker fee tier for one instrument (authenticated).

        GET /api/v5/account/trade-fee -- needs keys; paper mode has no
        account fee tier, so it reports unknown rather than inventing
        one. Returns ``{"ok": True, "symbol", "maker", "taker"}`` with
        maker/taker as non-negative cost fractions, or
        ``{"ok": False, "error", "symbol"}`` when the tier is unknown.

        Sign interpretation happens here, at the OKX boundary, and
        nowhere else: OKX reports charged fees negative-signed
        (2026-12-12 live signed read: maker -0.0008, taker -0.001),
        so ``_okx_fee_cost_fraction`` takes the magnitude. A missing
        or invalid maker/taker is unknown (fail-closed), never a
        defaulted zero; a genuine zero is known-zero.
        """
        if self._mode == self.PAPER:
            return {"ok": False,
                    "error": "paper mode has no account fee tier",
                    "symbol": symbol}
        path = (f"/api/v5/account/trade-fee?instType=SPOT"
                f"&instId={symbol}")
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers("GET", path, ""))
        if ("error" in data or data.get("code") != "0"
                or not data.get("data")):
            return {"ok": False,
                    "error": data.get("error",
                                      f"okx code {data.get('code')}"),
                    "symbol": symbol}
        row = data["data"][0]
        if not isinstance(row, dict):
            return {"ok": False, "error": "okx fee row unparsable",
                    "symbol": symbol}
        maker = _okx_fee_cost_fraction(row.get("maker"))
        taker = _okx_fee_cost_fraction(row.get("taker"))
        if maker is None or taker is None:
            return {"ok": False,
                    "error": ("okx fee row unparsable: maker/taker "
                              "missing or invalid -- fee tier "
                              "unknown, never defaulted"),
                    "symbol": symbol}
        return {"ok": True, "symbol": symbol,
                "maker": maker, "taker": taker}

    def _headers(self, method: str, path: str, body: Optional[str]) -> Dict[str, str]:
        # OKX requires the timestamp as ISO-8601 UTC (millisecond precision);
        # epoch-milliseconds parses as garbage and is rejected 50102 wholesale.
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        prehash = f"{ts}{method.upper()}{path}{body or ''}"
        digest = hmac.new(self._api_secret.encode(), prehash.encode(),
                          hashlib.sha256).digest()
        # OKX REQUIRES the signature Base64-encoded (hex is Binance/Bybit only).
        sign = base64.b64encode(digest).decode()
        hdrs = {
            "OK-ACCESS-KEY": self._api_key,
            "OK-ACCESS-SIGN": sign,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self._passphrase,
            "Content-Type": "application/json",
        }
        if self._mode == self.TESTNET:
            hdrs["x-simulated-trading"] = "1"
        return hdrs

    def fetch_ticker(self, symbol: str) -> Dict[str, Any]:
        path = f"/api/v5/market/ticker?instId={symbol}"
        data = self._request("GET", f"{self._base}{path}")
        if "error" in data or not data.get("data"):
            return {"ok": False, "error": data.get("error", "no ticker data"),
                    "symbol": symbol}
        row = data["data"][0]
        return {
            "ok": True, "symbol": symbol,
            "bid": float(row.get("bidPx", 0.0)),
            "ask": float(row.get("askPx", 0.0)),
        }

    def fetch_account_config(self) -> Dict[str, Any]:
        """Account level + auto-loan state (read-only).

        OKX spot tdMode depends on acctLv: 1/2 (spot / spot+futures)
        use ``cash``; 3/4 (multi-currency / portfolio margin) require
        ``cross``. autoLoan must stay off: cross margin with auto-loan
        could borrow against other holdings, which TraderAIG never
        authorizes implicitly."""
        cached = getattr(self, "_account_config_cache", None)
        if cached is not None:
            return cached
        path = "/api/v5/account/config"
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers("GET", path, ""))
        if "error" in data or data.get("code") != "0" or not data.get("data"):
            return {"ok": False,
                    "error": data.get("error",
                                      f"okx account config code {data.get('code')}")}
        row = data["data"][0] if isinstance(data["data"][0], dict) else {}
        try:
            acct_lv = int(row.get("acctLv"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "okx acctLv missing or invalid"}
        result = {"ok": True, "acct_lv": acct_lv,
                  "auto_loan": bool(row.get("autoLoan")),
                  "td_mode": "cross" if acct_lv in (3, 4) else "cash"}
        self._account_config_cache = result
        return result

    def place_market_order(self, symbol: str, side: str, qty: float,
                           client_order_id: str = "") -> Dict[str, Any]:
        self._guard_order()
        config = self.fetch_account_config()
        if not config.get("ok"):
            return {"ok": False, "symbol": symbol,
                    "error": ("okx_account_config_unavailable: "
                              f"{config.get('error')} -- order not sent")}
        if config.get("auto_loan"):
            return {"ok": False, "symbol": symbol,
                    "error": ("okx_auto_loan_enabled: refusing order; "
                              "auto-loan must stay off")}
        path = "/api/v5/trade/order"
        body = {
            "instId": symbol,
            "tdMode": config["td_mode"],
            "side": side.lower(),
            "ordType": "market",
            "sz": _truncate(6, qty),
        }
        if client_order_id:
            body["clOrdId"] = client_order_id[:32]
        raw = json.dumps(body)
        data = self._request("POST", f"{self._base}{path}", body=body,
                             headers=self._headers("POST", path, raw))
        if "error" in data:
            return {"ok": False, "error": data["error"], "symbol": symbol}
        code = data.get("code", "-1")
        if code == "0" and data.get("data"):
            return {
                "ok": True, "order_id": str(data["data"][0].get("ordId", "")),
                "symbol": symbol, "side": side,
                "filled": 0.0, "price": 0.0, "status": "submitted",
            }
        return {"ok": False, "error": f"okx code {code}", "symbol": symbol}

    def close_market_position(self, symbol: str, side: str, qty: float,
                              client_order_id: str = "") -> Dict[str, Any]:
        return self.place_market_order(symbol, "sell" if side.lower() == "buy" else "buy",
                                       qty, client_order_id=client_order_id)

    def query_order(self, symbol: str, *, order_id: str = "",
                    client_order_id: str = "") -> Dict[str, Any]:
        params = {"instId": symbol}
        if order_id:
            params["ordId"] = order_id
        elif client_order_id:
            params["clOrdId"] = client_order_id[:32]
        else:
            return {"ok": False, "error": "order_id or client_order_id is required"}
        query = urllib.parse.urlencode(params)
        path = f"/api/v5/trade/order?{query}"
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers("GET", path, ""))
        if "error" in data or data.get("code") != "0":
            return {"ok": False, "error": data.get("error", f"okx code {data.get('code')}")}
        rows = data.get("data") or []
        if not rows:
            return {"ok": False, "error": "okx order lookup returned no order"}
        row = rows[0]
        status = {
            "live": "submitted",
            "partially_filled": "partial",
            "filled": "filled",
            "canceled": "cancelled",
            "mmp_canceled": "cancelled",
        }.get(str(row.get("state", "")).lower(), "unknown")
        return {
            "ok": True,
            "order_id": str(row.get("ordId", order_id)),
            "client_order_id": str(row.get("clOrdId", client_order_id)),
            "status": status,
            "filled": float(row.get("accFillSz", 0.0) or 0.0),
            "price": float(row.get("avgPx", 0.0) or 0.0),
        }

    def fetch_balances(self) -> Dict[str, Any]:
        """Trading-account balances with OKX's own USD valuation.

        ``totalEq`` is the account equity in USD and each detail's
        ``eqUsd`` values that currency -- a multi-currency demo
        account (BTC/ETH/USDT/OKB) is funded even though no single
        USDT line equals its equity. Missing totalEq stays None
        (unknown), never a guessed sum of unlike units."""
        path = "/api/v5/account/balance"
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers("GET", path, ""))
        if "error" in data:
            return {"ok": False, "error": data["error"]}
        items = {}
        equity_usd = None
        adj_equity_usd = None
        if data.get("data") and isinstance(data["data"][0], dict):
            account = data["data"][0]
            equity_usd = _okx_float(account.get("totalEq"))
            adj_equity_usd = _okx_float(account.get("adjEq"))
            for line in account.get("details", []):
                if not isinstance(line, dict):
                    continue
                avail = _okx_float(line.get("availEq")) or 0.0
                frozen = _okx_float(line.get("frozenBal")) or 0.0
                eq_usd = _okx_float(line.get("eqUsd"))
                if avail or frozen or eq_usd:
                    items[line.get("ccy", "")] = {
                        "free": avail, "locked": frozen,
                        "eq_usd": eq_usd}
        return {"ok": True, "balances": items,
                "equity_usd": equity_usd,
                "adj_equity_usd": adj_equity_usd}

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300) -> list:
        count = max(50, min(int(count), 300))
        bar = _TF_INTERVAL_OKX.get(timeframe, "15m")
        path = (f"/api/v5/market/candles?instId={symbol}"
                f"&bar={bar}&limit={count}")
        data = self._request("GET", f"{self._base}{path}")
        rows = data.get("data") or []
        if "error" in data or not rows:
            return []
        rows = list(reversed(rows))  # OKX returns newest first
        return self._mk_candles(symbol=symbol, timeframe=timeframe, rows=[
            (float(r[0]) / 1000.0, r[1], r[2], r[3], r[4], r[5]) for r in rows
        ])

    def fetch_history_candles(self, symbol: str, timeframe: str = "M1",
                              count: int = 300,
                              before_ms: Optional[int] = None) -> list:
        """Public history candles for the lab's CEX leg (no keys needed).

        Reads ``/api/v5/market/history-candles`` -- the endpoint that
        serves older bars (``/market/candles`` caps at the latest 1,440).
        OKX returns newest first; rows are flipped to oldest first, like
        :meth:`fetch_candles`. ``before_ms`` is a cursor in
        milliseconds: it is sent as the ``after`` query parameter -- OKX's
        ``after`` walks BACKWARD in time (``before`` walks forward), so
        the lab pages by passing the oldest timestamp seen so far.
        ``count`` is clamped to OKX's 1..300 per call; callers page for
        more.
        """
        count = max(1, min(int(count), 300))
        bar = _TF_INTERVAL_OKX.get(timeframe, "1m")
        path = (f"/api/v5/market/history-candles?instId={symbol}"
                f"&bar={bar}&limit={count}")
        if before_ms is not None:
            path += f"&after={int(before_ms)}"
        data = self._request("GET", f"{self._base}{path}")
        rows = data.get("data") or []
        if "error" in data or not rows:
            return []
        rows = list(reversed(rows))  # OKX returns newest first
        return self._mk_candles(symbol=symbol, timeframe=timeframe, rows=[
            (float(r[0]) / 1000.0, r[1], r[2], r[3], r[4], r[5]) for r in rows
        ])


class BybitVenue(VenueAdapter):
    name = "bybit"

    BASE_MAIN = "https://api.bybit.com"
    BASE_TEST = "https://api-testnet.bybit.com"

    def __init__(self, mode: Optional[str] = None,
                 api_key: str = "", api_secret: str = "",
                 passphrase: str = "",
                 account_id: str = "") -> None:
        # Bybit has no passphrase; accepted and ignored so the
        # generic bound-venue construction stays uniform.
        # Testnet reads ONLY the demo slots; live keys never back
        # a testnet profile (and vice versa).
        key_slot = ("cex.bybit.api_key" if mode == self.LIVE
                    else "cex.bybit.demo_api_key")
        secret_slot = ("cex.bybit.api_secret" if mode == self.LIVE
                       else "cex.bybit.demo_api_secret")
        key = api_key or _secret(key_slot, account_id=account_id,
                                 venue=self.name, field="api_key")
        secret = api_secret or _secret(secret_slot, account_id=account_id,
                                       venue=self.name, field="api_secret")
        super().__init__(mode=mode, api_key=key, api_secret=secret,
                         account_id=account_id)

    @property
    def _base(self) -> str:
        return self.BASE_TEST if self._mode == self.TESTNET else self.BASE_MAIN

    def _headers(self, path: str, body: Optional[Dict[str, Any]],
                 query: str = "") -> Dict[str, str]:
        ts = str(int(time.time() * 1000))
        body_str = json.dumps(body) if body is not None else ""
        payload = f"{ts}{self._api_key}1000{query or body_str}"
        sign = hmac.new(self._api_secret.encode(), payload.encode(),
                        hashlib.sha256).hexdigest()
        return {
            "X-BAPI-API-KEY": self._api_key,
            "X-BAPI-SIGN": sign,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": "1000",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _native(symbol: str) -> str:
        """Bybit spot ids are unhyphenated (BTCUSDT). Accept the
        OKX-style id defensively; the explicit per-exchange table
        is the normal source."""
        return str(symbol or "").replace("-", "").upper()

    def fetch_instruments(self) -> list:
        """Public spot instrument list, normalized to the bind's
        row shape. Cursor-paged; [] on any error (fail-closed)."""
        out = []
        cursor = ""
        for _ in range(10):
            query = "category=spot&limit=1000"
            if cursor:
                query += f"&cursor={urllib.parse.quote(cursor)}"
            data = self._request(
                "GET", f"{self._base}/v5/market/instruments-info?{query}")
            if "error" in data or data.get("retCode") != 0:
                return []
            result = data.get("result") or {}
            for row in result.get("list") or []:
                if not isinstance(row, dict) or not row.get("symbol"):
                    continue
                if str(row.get("status") or "Trading") != "Trading":
                    continue
                lot = row.get("lotSizeFilter") or {}
                price = row.get("priceFilter") or {}
                out.append({
                    "instId": str(row["symbol"]),
                    "baseCcy": row.get("baseCoin"),
                    "quoteCcy": row.get("quoteCoin"),
                    "minSz": lot.get("minOrderQty"),
                    "tickSz": price.get("tickSize"),
                    "lotSz": lot.get("basePrecision"),
                })
            cursor = str(result.get("nextPageCursor") or "")
            if not cursor:
                break
        return out

    def fetch_trade_fee(self, symbol: str) -> Dict[str, Any]:
        """Authenticated maker/taker tier; unknown without keys,
        never defaulted. Bybit reports positive cost fractions."""
        native = self._native(symbol)
        if self._mode == self.PAPER or not self._api_key:
            return {"ok": False,
                    "error": "bybit fee tier needs account keys",
                    "symbol": native}
        query = f"category=spot&symbol={native}"
        path = f"/v5/account/fee-rate?{query}"
        data = self._request(
            "GET", f"{self._base}{path}",
            headers=self._headers(path, None, query))
        rows = (data.get("result") or {}).get("list") or []
        if "error" in data or data.get("retCode") != 0 or not rows:
            return {"ok": False,
                    "error": data.get(
                        "error", f"bybit retCode {data.get('retCode')}"),
                    "symbol": native}
        try:
            maker = float(rows[0]["makerFeeRate"])
            taker = float(rows[0]["takerFeeRate"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bybit fee row unparsable",
                    "symbol": native}
        if maker < 0 or taker < 0:
            return {"ok": False,
                    "error": "bybit fee row negative -- unknown",
                    "symbol": native}
        return {"ok": True, "symbol": native,
                "maker": maker, "taker": taker}

    def fetch_history_candles(self, symbol: str, timeframe: str = "M1",
                              count: int = 300,
                              before_ms: Optional[int] = None) -> list:
        """Public klines, paged backward with ``end`` so the lab
        leg can read 3,000 M1 bars (Bybit caps one call at
        1,000). Oldest first, deduplicated by timestamp."""
        native = self._native(symbol)
        want = max(1, int(count))
        interval = _TF_INTERVAL_BYBIT.get(timeframe, "1")
        by_ts: Dict[float, tuple] = {}
        end = int(before_ms) if before_ms is not None else None
        while len(by_ts) < want:
            limit = min(1000, want - len(by_ts))
            path = (f"/v5/market/kline?category=spot&symbol={native}"
                    f"&interval={interval}&limit={limit}")
            if end is not None:
                path += f"&end={end}"
            data = self._request("GET", f"{self._base}{path}")
            rows = (data.get("result") or {}).get("list") or []
            if "error" in data or data.get("retCode") != 0 or not rows:
                break
            oldest = None
            for r in rows:
                ts = float(r[0]) / 1000.0
                by_ts[ts] = (ts, r[1], r[2], r[3], r[4], r[5])
                oldest = ts if oldest is None else min(oldest, ts)
            if oldest is None or len(rows) < limit:
                break
            end = int(oldest * 1000) - 1
        rows = [by_ts[ts] for ts in sorted(by_ts)][-want:]
        return self._mk_candles(symbol=native, timeframe=timeframe,
                                rows=rows)

    def fetch_ticker(self, symbol: str) -> Dict[str, Any]:
        symbol = self._native(symbol)
        path = f"/v5/market/tickers?category=spot&symbol={symbol}"
        data = self._request("GET", f"{self._base}{path}")
        row = (data.get("result") or {}).get("list") or []
        if "error" in data or not row:
            return {"ok": False, "error": data.get("error", "no ticker data"),
                    "symbol": symbol}
        return {
            "ok": True, "symbol": symbol,
            "bid": float(row[0].get("bid1Price", 0.0)),
            "ask": float(row[0].get("ask1Price", 0.0)),
        }

    def place_market_order(self, symbol: str, side: str, qty: float,
                           client_order_id: str = "") -> Dict[str, Any]:
        self._guard_order()
        symbol = self._native(symbol)
        body = {
            "category": "spot",
            "symbol": symbol,
            "side": "Buy" if side.lower() == "buy" else "Sell",
            "orderType": "Market",
            "qty": _truncate(6, qty),
            "timeInForce": "IOC",
        }
        if client_order_id:
            body["orderLinkId"] = client_order_id[:36]
        path = "/v5/order/create"
        data = self._request("POST", f"{self._base}{path}", body=body,
                             headers=self._headers(path, body))
        if "error" in data:
            return {"ok": False, "error": data["error"], "symbol": symbol}
        ret = data.get("result") or {}
        if data.get("retCode") == 0:
            return {
                "ok": True, "order_id": str(ret.get("orderId", "")),
                "symbol": symbol, "side": side,
                "filled": 0.0, "price": 0.0, "status": str(ret.get("orderStatus", "")),
            }
        return {"ok": False, "error": f"bybit retCode {data.get('retCode')}",
                "symbol": symbol}

    def close_market_position(self, symbol: str, side: str, qty: float,
                              client_order_id: str = "") -> Dict[str, Any]:
        return self.place_market_order(symbol, "sell" if side.lower() == "buy" else "buy",
                                       qty, client_order_id=client_order_id)

    def query_order(self, symbol: str, *, order_id: str = "",
                    client_order_id: str = "") -> Dict[str, Any]:
        symbol = self._native(symbol)
        params: Dict[str, Any] = {"category": "spot", "symbol": symbol}
        if order_id:
            params["orderId"] = order_id
        elif client_order_id:
            params["orderLinkId"] = client_order_id[:36]
        else:
            return {"ok": False, "error": "order_id or client_order_id is required"}
        query = urllib.parse.urlencode(params)
        path = f"/v5/order/realtime?{query}"
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers(path, None, query))
        if "error" not in data and data.get("retCode") == 0:
            rows = (data.get("result") or {}).get("list") or []
        else:
            rows = []
        if not rows:
            history_path = f"/v5/order/history?{query}"
            data = self._request(
                "GET", f"{self._base}{history_path}",
                headers=self._headers(history_path, None, query))
            if "error" in data or data.get("retCode") != 0:
                return {"ok": False, "error": data.get(
                    "error", f"bybit retCode {data.get('retCode')}")}
            rows = (data.get("result") or {}).get("list") or []
        if not rows:
            return {"ok": False, "error": "bybit order lookup returned no order"}
        row = rows[0]
        status = {
            "new": "submitted",
            "partiallyfilled": "partial",
            "filled": "filled",
            "cancelled": "cancelled",
            "partiallyfilledcanceled": "cancelled",
            "rejected": "rejected",
        }.get(str(row.get("orderStatus", "")).replace("_", "").lower(),
              "unknown")
        return {
            "ok": True,
            "order_id": str(row.get("orderId", order_id)),
            "client_order_id": str(row.get("orderLinkId", client_order_id)),
            "status": status,
            "filled": float(row.get("cumExecQty", 0.0) or 0.0),
            "price": float(row.get("avgPrice", 0.0) or 0.0),
        }

    def fetch_balances(self) -> Dict[str, Any]:
        query = "accountType=UNIFIED"
        path = f"/v5/account/wallet-balance?{query}"
        data = self._request("GET", f"{self._base}{path}",
                             headers=self._headers(path, None, query))
        if "error" in data or data.get("retCode") != 0:
            return {"ok": False, "error": data.get(
                "error", f"bybit retCode {data.get('retCode')}")}
        items = {}
        for acct in ((data.get("result") or {}).get("list") or []):
            for coin in acct.get("coin", []):
                try:
                    total = float(coin.get("walletBalance", 0.0) or 0.0)
                    free = float(
                        coin.get("availableToWithdraw", total) or 0.0)
                except (TypeError, ValueError):
                    continue
                locked = max(0.0, total - free)
                if free or locked:
                    items[coin.get("coin", "")] = {
                        "free": free, "locked": locked}
        return {"ok": True, "balances": items}

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300) -> list:
        symbol = self._native(symbol)
        count = max(50, min(int(count), 1000))
        interval = _TF_INTERVAL_BYBIT.get(timeframe, "15")
        path = (f"/v5/market/kline?category=spot&symbol={symbol}"
                f"&interval={interval}&limit={count}")
        data = self._request("GET", f"{self._base}{path}")
        rows = (data.get("result") or {}).get("list") or []
        if "error" in data or not rows:
            return []
        # Bybit returns newest first: [start, open, high, low, close, volume, turnover]
        normalized = []
        for r in reversed(rows):
            normalized.append((float(r[0]) / 1000.0, r[1], r[2], r[3], r[4], r[5]))
        return self._mk_candles(symbol=symbol, timeframe=timeframe, rows=normalized)


_VENUES = {
    "binance": BinanceVenue,
    "okx": OKXVenue,
    "bybit": BybitVenue,
}


def build_venue(name: str, mode: Optional[str] = None,
                account_id: str = "", **kwargs) -> VenueAdapter:
    """Build a venue adapter or fail loudly on unknown venues."""
    cls = _VENUES.get((name or "").lower())
    if cls is None:
        raise ValueError(f"unknown CEX venue: {name}")
    return cls(mode=mode or settings.cex.mode, account_id=account_id,
               **kwargs)
