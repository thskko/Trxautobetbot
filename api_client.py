import asyncio
import hashlib
import json
import os
import random
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import aiohttp


def _md5_lower(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest().lower()


def _sign_payload(payload: Dict[str, Any], secret_key: str = "") -> str:
    filtered = {
        k: v
        for k, v in payload.items()
        if v is not None and v != "" and k not in ("signature", "sign")
    }
    sorted_keys = sorted(filtered.keys())
    base_str = "&".join(f"{k}={filtered[k]}" for k in sorted_keys)
    if secret_key:
        return _md5_lower(f"{base_str}&key={secret_key}")
    return _md5_lower(base_str)


class SixLotteryClient:
    """
    Resilient async API client for lottery history polling, balance lookup,
    and real-money bet placement with rate-limit / timeout / debug guards.
    """

    DEFAULT_BASE_URL = os.getenv("LOTTERY_API_BASE_URL", "https://6lotteryapi.com").rstrip("/")
    DEFAULT_SIGN_KEY = os.getenv("LOTTERY_SIGN_KEY", "")

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_sec: float = 8.0,
        rate_limit_cooldown_sec: float = 12.0,
    ) -> None:
        self.base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self.timeout_sec = float(timeout_sec)
        self.rate_limit_cooldown_sec = float(rate_limit_cooldown_sec)

        self._session: Optional[aiohttp.ClientSession] = None
        self._session_lock = asyncio.Lock()

        self._global_cooldown_until: float = 0.0
        self._endpoint_cooldown_until: Dict[str, float] = {}
        self._endpoint_fail_streak: Dict[str, int] = {}

        self.username: str = os.getenv("LOTTERY_USERNAME", "").strip()
        self.password: str = os.getenv("LOTTERY_PASSWORD", "").strip()
        self.token: str = os.getenv("LOTTERY_TOKEN", "").strip()
        self.user_info: Dict[str, Any] = {}
        self.last_error: str = ""

    def set_credentials(self, username: str, password: str) -> None:
        self.username = (username or "").strip()
        self.password = (password or "").strip()

    async def ensure_authenticated(self, force: bool = False) -> bool:
        if self.token and not force:
            return True
        if self.username and self.password:
            ok, _ = await self.login(self.username, self.password)
            return ok
        return bool(self.token)

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is not None and not self._session.closed:
            return self._session
        async with self._session_lock:
            if self._session is None or self._session.closed:
                timeout = aiohttp.ClientTimeout(
                    total=self.timeout_sec,
                    connect=min(4.0, self.timeout_sec),
                    sock_read=self.timeout_sec,
                )
                connector = aiohttp.TCPConnector(
                    limit=20,
                    limit_per_host=10,
                    ttl_dns_cache=300,
                    enable_cleanup_closed=True,
                )
                headers = {
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/json;charset=UTF-8",
                    "User-Agent": (
                        "Mozilla/5.0 (Linux; Android 14; Redmi 14C) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/130.0.0.0 Mobile Safari/537.36"
                    ),
                }
                self._session = aiohttp.ClientSession(
                    timeout=timeout,
                    connector=connector,
                    headers=headers,
                )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def set_token(self, token: str) -> None:
        self.token = (token or "").strip()

    def _auth_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if self.token:
            headers["Authorization"] = (
                self.token if self.token.lower().startswith("bearer ") else f"Bearer {self.token}"
            )
            headers["token"] = self.token
        return headers

    def _remaining_cooldown(self, endpoint_key: str) -> float:
        now = time.monotonic()
        ep_cd = self._endpoint_cooldown_until.get(endpoint_key, 0.0)
        return max(0.0, self._global_cooldown_until - now, ep_cd - now)

    def _apply_rate_limit(self, endpoint_key: str, retry_after: Optional[float] = None) -> float:
        now = time.monotonic()
        streak = self._endpoint_fail_streak.get(endpoint_key, 0) + 1
        self._endpoint_fail_streak[endpoint_key] = streak

        base_wait = retry_after if (retry_after and retry_after > 0) else self.rate_limit_cooldown_sec
        jitter = random.uniform(0.3, 1.5)
        wait_sec = min(60.0, base_wait * min(3.0, 1.0 + 0.25 * (streak - 1)) + jitter)

        self._endpoint_cooldown_until[endpoint_key] = max(
            self._endpoint_cooldown_until.get(endpoint_key, 0.0), now + wait_sec
        )
        self._global_cooldown_until = max(
            self._global_cooldown_until, now + min(wait_sec, self.rate_limit_cooldown_sec)
        )
        return wait_sec

    def _clear_fail_streak(self, endpoint_key: str) -> None:
        self._endpoint_fail_streak[endpoint_key] = 0

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        endpoint_tag: Optional[str] = None,
        max_retries: int = 2,
    ) -> Tuple[bool, Any, Optional[int]]:
        clean_path = "/" + path.lstrip("/")
        ep_key = endpoint_tag or clean_path
        url = f"{self.base_url}{clean_path}"

        for attempt in range(max_retries + 1):
            cd = self._remaining_cooldown(ep_key)
            if cd > 0:
                await asyncio.sleep(min(cd, 5.0))

            session = await self.get_session()
            headers = self._auth_headers()
            try:
                req_kwargs: Dict[str, Any] = {"headers": headers}
                if params is not None:
                    req_kwargs["params"] = params
                if payload is not None and method.upper() != "GET":
                    req_kwargs["json"] = payload

                async with session.request(method.upper(), url, **req_kwargs) as resp:
                    status = resp.status
                    raw_text = await resp.text()

                    if status == 429:
                        ra_hdr = resp.headers.get("Retry-After")
                        retry_after: Optional[float] = None
                        if ra_hdr:
                            try:
                                retry_after = float(ra_hdr)
                            except ValueError:
                                retry_after = None
                        wait_sec = self._apply_rate_limit(ep_key, retry_after)
                        self.last_error = f"HTTP 429 on {ep_key} (cooldown {wait_sec:.1f}s)"
                        if attempt < max_retries:
                            await asyncio.sleep(min(wait_sec, 4.0))
                            continue
                        return False, {"code": 429, "msg": self.last_error}, status

                    if status >= 500:
                        self.last_error = f"HTTP {status} on {ep_key}"
                        if attempt < max_retries:
                            await asyncio.sleep(0.8 * (attempt + 1))
                            continue
                        return False, {"code": status, "msg": self.last_error}, status

                    self._clear_fail_streak(ep_key)
                    try:
                        parsed = json.loads(raw_text) if raw_text else {}
                    except Exception:
                        parsed = {"raw": raw_text}

                    if status >= 400:
                        self.last_error = f"HTTP {status}: {parsed}"
                        return False, parsed, status

                    return True, parsed, status

            except asyncio.TimeoutError:
                self.last_error = f"Timed out ({ep_key})"
                if attempt < max_retries:
                    await asyncio.sleep(0.6 * (attempt + 1))
                    continue
                return False, {"code": -1, "msg": self.last_error}, None
            except aiohttp.ClientError as exc:
                self.last_error = f"ClientError ({ep_key}): {exc}"
                if attempt < max_retries:
                    await asyncio.sleep(0.6 * (attempt + 1))
                    continue
                return False, {"code": -2, "msg": self.last_error}, None
            except Exception as exc:
                self.last_error = f"Unexpected ({ep_key}): {exc}"
                return False, {"code": -3, "msg": self.last_error}, None

        return False, {"code": -1, "msg": self.last_error or "Request failed"}, None

    async def login(self, username: Optional[str] = None, password: Optional[str] = None) -> Tuple[bool, str]:
        u = (username if username is not None else self.username).strip()
        p = (password if password is not None else self.password).strip()
        if u or p:
            self.set_credentials(u, p)

        candidates = [
            (
                "/api/webapi/Login",
                {
                    "username": u,
                    "pwd": p,
                    "password": p,
                    "phonetype": 1,
                    "logintype": "mobile",
                    "random": uuid.uuid4().hex[:16],
                },
            ),
            (
                "/api/webapi/login",
                {
                    "mobile": u,
                    "username": u,
                    "password": p,
                },
            ),
        ]
        for path, body in candidates:
            signed = dict(body)
            signed["signature"] = _sign_payload(signed, self.DEFAULT_SIGN_KEY)
            ok, data, _ = await self._request_json("POST", path, payload=signed, endpoint_tag="Login")
            if ok and isinstance(data, dict):
                code = data.get("code")
                msg = str(data.get("msg") or data.get("message") or "")
                inner = data.get("data") if isinstance(data.get("data"), dict) else data
                token = ""
                if isinstance(inner, dict):
                    token = str(
                        inner.get("token")
                        or inner.get("tokenHeader")
                        or inner.get("access_token")
                        or ""
                    ).strip()
                if token:
                    self.set_token(token)
                    self.user_info = inner if isinstance(inner, dict) else {}
                    return True, msg or "Login successful"
                if code in (0, 200, "0", "200"):
                    self.user_info = inner if isinstance(inner, dict) else {}
                    return True, msg or "Login successful"
        return False, self.last_error or "Login failed"

    async def get_balance(self) -> Tuple[bool, float, str]:
        paths = [
            "/api/webapi/GetUserAmount",
            "/api/webapi/getUserAmount",
            "/api/webapi/GetBalance",
        ]
        for path in paths:
            body = {"random": uuid.uuid4().hex[:16], "timestamp": int(time.time())}
            body["signature"] = _sign_payload(body, self.DEFAULT_SIGN_KEY)
            ok, data, _ = await self._request_json("POST", path, payload=body, endpoint_tag="GetBalance")
            if ok and isinstance(data, dict):
                inner = data.get("data") if isinstance(data.get("data"), dict) else data
                if isinstance(inner, dict):
                    for key in ("amount", "balance", "money", "balanceAmount", "userAmount"):
                        if key in inner and inner[key] is not None:
                            try:
                                return True, float(str(inner[key]).replace(",", "")), "OK"
                            except ValueError:
                                pass
        return False, 0.0, self.last_error or "Balance lookup failed"

    async def get_history(
        self,
        type_id: int,
        page_no: int = 1,
        page_size: int = 20,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        is_trx = int(type_id) == 13
        endpoints = (
            [
                ("/api/webapi/GetTRXNoaverageEMList", "TRX_HISTORY"),
                ("/api/webapi/GetNoaverageEMList", "WG_HISTORY"),
            ]
            if is_trx
            else [
                ("/api/webapi/GetNoaverageEMList", "WG_HISTORY"),
                ("/api/webapi/GetTRXNoaverageEMList", "TRX_HISTORY"),
            ]
        )

        for path, tag in endpoints:
            payload: Dict[str, Any] = {
                "typeId": int(type_id),
                "pageNo": int(page_no),
                "pageSize": int(page_size),
                "language": 0,
                "random": uuid.uuid4().hex[:16],
                "timestamp": int(time.time()),
            }
            payload["signature"] = _sign_payload(payload, self.DEFAULT_SIGN_KEY)
            ok, data, status = await self._request_json("POST", path, payload=payload, endpoint_tag=tag)
            code = data.get("code") if isinstance(data, dict) else None
            msg = str((data.get("msg") or data.get("message") or "")) if isinstance(data, dict) else str(data)
            inner = data.get("data") if isinstance(data, dict) else None
            rows: List[Dict[str, Any]] = []
            if isinstance(inner, dict):
                for k in ("list", "records", "rows", "data"):
                    if isinstance(inner.get(k), list):
                        rows = inner[k]
                        break
            elif isinstance(inner, list):
                rows = inner

            print(
                f"[HIST_DEBUG] typeId={type_id} path={path} ok={ok} status={status} "
                f"code={code} msg={msg} rows_len={len(rows)}",
                flush=True,
            )

            if ok and rows:
                return True, rows, msg or "OK"
            if ok and code in (0, 200, "0", "200") and isinstance(rows, list):
                return True, rows, msg or "OK"

        return False, [], self.last_error or "History fetch failed"

    async def get_history_list(
        self,
        type_id: int,
        page_no: int = 1,
        page_size: int = 20,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        return await self.get_history(type_id=type_id, page_no=page_no, page_size=page_size)

    async def place_bet(
        self,
        *,
        type_id: int,
        issue_number: str,
        side: str,
        amount: float,
        mode: str = "REAL",
    ) -> Tuple[bool, str]:
        side_norm = (side or "").strip().upper()
        select_type = 2 if side_norm in ("B", "BIG") else 1
        amt_int = max(1, int(round(float(amount))))
        chip_amount = 100 if amt_int % 100 == 0 else (10 if amt_int % 10 == 0 else 1)
        computed_count = max(1, amt_int // chip_amount)

        is_trx = int(type_id) == 13
        endpoints = (
            ["/api/webapi/GameTRXBetting", "/api/webapi/GameBetting"]
            if is_trx
            else ["/api/webapi/GameBetting", "/api/webapi/GameTRXBetting"]
        )

        last_msg = "Bet rejected"
        for ep in endpoints:
            payload: Dict[str, Any] = {
                "typeId": int(type_id),
                "issueNumber": str(issue_number),
                "selectType": select_type,
                "betCount": computed_count,
                "amount": chip_amount,
                "totalAmount": amt_int,
                "gameType": int(type_id),
                "language": 0,
                "random": uuid.uuid4().hex[:16],
                "timestamp": int(time.time()),
            }
            payload["signature"] = _sign_payload(payload, self.DEFAULT_SIGN_KEY)

            ok_req, data, status = await self._request_json(
                "POST", ep, payload=payload, endpoint_tag="GameBetting", max_retries=1
            )
            if not ok_req:
                err_msg = data.get("msg") if isinstance(data, dict) else str(data)
                print(
                    f"[BET_DEBUG] ep={ep} mode={mode} typeId={type_id} issue={issue_number} "
                    f"amt={chip_amount} cnt={computed_count} sel={select_type} status={status} err={err_msg}",
                    flush=True,
                )
                last_msg = str(err_msg or self.last_error or "Request failed")
                continue

            code = data.get("code") if isinstance(data, dict) else None
            msg = (
                str(data.get("msg") or data.get("message") or data)
                if isinstance(data, dict)
                else str(data)
            )
            print(
                f"[BET_DEBUG] ep={ep} mode={mode} typeId={type_id} issue={issue_number} "
                f"amt={chip_amount} cnt={computed_count} sel={select_type} code={code} msg={msg} raw={data}",
                flush=True,
            )
            last_msg = msg

            ok = code in (0, 200, "0", "200") or "success" in msg.lower()
            if ok:
                return True, msg
            if "do not resubmit" in msg.lower() or "amount" in msg.lower():
                return False, msg

        return False, last_msg


LotteryApiClient = SixLotteryClient
