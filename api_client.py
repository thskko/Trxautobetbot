import asyncio
import hashlib
import json
import os
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple
import aiohttp


BASE_URL = "https://6lotteryapi.com/api/webapi"
ORIGIN = "https://6win598.com"
REFERER = "https://6win598.com/"
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
)
DEFAULT_DEVICE_ID = "4edecdcc93e2ac82ff6a580f1ccf85c3"
EXCLUDED_SIGN_KEYS = {"signature", "track", "xosoBettingData", "timestamp"}
ALLOWED_CHIPS = (100000, 10000, 1000, 100)


def digit_to_bs(digit: int) -> str:
    """0-4 -> S (Small), 5-9 -> B (Big)."""
    return "B" if int(digit) >= 5 else "S"


def make_random_hex() -> str:
    return uuid.uuid4().hex


def make_timestamp() -> int:
    return int(time.time())


def build_sign_object(payload: Dict[str, Any]) -> Dict[str, Any]:
    filtered: Dict[str, Any] = {}
    for k in sorted(payload.keys()):
        if k in EXCLUDED_SIGN_KEYS:
            continue
        v = payload[k]
        if v is not None and v != "":
            filtered[k] = v
    return filtered


def build_signature(payload: Dict[str, Any], secret_key: str = "") -> str:
    sign_obj = build_sign_object(payload)
    compact_json = json.dumps(sign_obj, ensure_ascii=False, separators=(",", ":"))
    prefix = os.getenv("SIGNATURE_PREFIX", "")
    suffix = secret_key or os.getenv("SIGNATURE_SECRET", "")
    raw_to_hash = f"{prefix}{compact_json}{suffix}"
    return hashlib.md5(raw_to_hash.encode("utf-8")).hexdigest().upper()


class SixLotteryClient:
    def __init__(self, signature_secret: Optional[str] = None) -> None:
        env_secret = os.getenv("SIGNATURE_SECRET", "")
        self.signature_secret = signature_secret if signature_secret is not None else env_secret
        self.token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.token_expires_at: float = 0.0
        self.username: Optional[str] = None
        self.password: Optional[str] = None
        self.device_id: str = DEFAULT_DEVICE_ID
        self.last_error: str = ""
        self._last_relogin_attempt: float = 0.0
        self._session: Optional[aiohttp.ClientSession] = None
        self._bet_lock: asyncio.Lock = asyncio.Lock()
        self.on_token_updated: Optional[Callable[["SixLotteryClient"], None]] = None

    def set_credentials(self, username: str, password: str) -> None:
        self.username = username.strip()
        self.password = password

    def apply_token_bundle(
        self,
        token: Optional[str],
        refresh_token: Optional[str],
        expires_at: float,
    ) -> None:
        self.token = token
        self.refresh_token = refresh_token
        self.token_expires_at = expires_at

    def clear_auth(self) -> None:
        self.token = None
        self.refresh_token = None
        self.token_expires_at = 0.0
        self.username = None
        self.password = None

    def _notify_token_updated(self) -> None:
        if self.on_token_updated:
            try:
                self.on_token_updated(self)
            except Exception:
                pass

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=25, ttl_dns_cache=300, force_close=False)
            default_timeout = aiohttp.ClientTimeout(total=8.0, connect=3.5, sock_read=5.0)
            self._session = aiohttp.ClientSession(connector=connector, timeout=default_timeout)
        return self._session

    async def reset_session(self) -> None:
        try:
            if self._session and not self._session.closed:
                await self._session.close()
        except Exception:
            pass
        self._session = None

    async def close(self) -> None:
        await self.reset_session()

    def _headers(self, auth_token: Optional[str] = None, with_auth: bool = True) -> Dict[str, str]:
        headers = {
            "authority": "6lotteryapi.com",
            "accept": "application/json, text/plain, */*",
            "accept-language": "en-US,en;q=0.9",
            "ar-origin": ORIGIN,
            "ar-real-ip": "",
            "content-type": "application/json;charset=UTF-8",
            "origin": ORIGIN,
            "referer": REFERER,
            "sec-ch-ua": '"Chromium";v="137", "Not/A)Brand";v="24"',
            "sec-ch-ua-mobile": "?1",
            "sec-ch-ua-platform": '"Android"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "cross-site",
            "user-agent": USER_AGENT,
            "x-app-type": "H5",
        }
        chosen = auth_token if auth_token is not None else (self.token if with_auth else "")
        if with_auth and chosen:
            headers["authorization"] = chosen if chosen.startswith("Bearer ") else f"Bearer {chosen}"
        else:
            headers["authorization"] = ""
        return headers

    def _signed_payload(self, extra: Dict[str, Any]) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            **extra,
            "language": 7,
            "random": make_random_hex(),
        }
        payload["signature"] = build_signature(payload, self.signature_secret)
        payload["timestamp"] = make_timestamp()
        return payload

    @staticmethod
    def _extract_token_bundle(data: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], float]:
        if not isinstance(data, dict):
            return None, None, 0.0
        d = data.get("data")
        token: Optional[str] = None
        refresh: Optional[str] = None
        expires_at: float = time.time() + 1500.0

        if isinstance(d, dict):
            for key in ("token", "accessToken", "tokenCode", "jwtToken", "Authorization"):
                if d.get(key):
                    token = str(d[key])
                    break
            if d.get("refreshToken"):
                refresh = str(d["refreshToken"])
            raw_exp = d.get("expiresIn")
            if raw_exp is not None:
                try:
                    exp_val = float(raw_exp)
                    if exp_val > 1_000_000_000:
                        expires_at = exp_val
                    elif exp_val > 60:
                        expires_at = time.time() + exp_val
                except (ValueError, TypeError):
                    pass

        if not token:
            for key in ("token", "accessToken", "data"):
                val = data.get(key)
                if isinstance(val, str) and len(val) > 20:
                    token = val
                    break

        return token, refresh, expires_at

    async def login(self, username: str, password: str, device_id: Optional[str] = None) -> Tuple[bool, str]:
        self.username = username.strip()
        self.password = password
        if device_id:
            self.device_id = device_id.strip()

        body = self._signed_payload({
            "username": self.username,
            "pwd": password,
            "phonetype": 1,
            "logintype": "mobile",
            "packId": "",
            "deviceId": self.device_id,
            "pixelId": "",
            "fbcId": "",
            "fbc": "",
            "fbp": "",
            "adId": "",
        })

        try:
            session = await self._get_session()
            url = f"{BASE_URL}/Login"
            req_timeout = aiohttp.ClientTimeout(total=10.0, connect=4.0)
            async with session.post(url, json=body, headers=self._headers(with_auth=False), timeout=req_timeout) as resp:
                data = await resp.json(content_type=None)
        except Exception as exc:
            await self.reset_session()
            self.last_error = f"Login timeout/net error: {exc}"
            return False, self.last_error

        token, refresh, expires_at = self._extract_token_bundle(data)
        if token:
            self.token = token
            self.refresh_token = refresh
            self.token_expires_at = expires_at
            self.last_error = ""
            self._notify_token_updated()
            return True, "Login successful."

        msg = data.get("msg") or data.get("message") or str(data)
        self.last_error = f"Login failed: {msg}"
        return False, self.last_error

    async def refresh_access_token(self) -> bool:
        if not self.refresh_token:
            return False
        try:
            body = self._signed_payload({})
            session = await self._get_session()
            url = f"{BASE_URL}/RefreshToken"
            req_timeout = aiohttp.ClientTimeout(total=7.0, connect=3.0)
            async with session.post(
                url,
                json=body,
                headers=self._headers(auth_token=self.refresh_token, with_auth=True),
                timeout=req_timeout,
            ) as resp:
                if resp.status != 200:
                    return False
                data = await resp.json(content_type=None)

            token, new_refresh, expires_at = self._extract_token_bundle(data)
            if token:
                self.token = token
                if new_refresh:
                    self.refresh_token = new_refresh
                self.token_expires_at = expires_at
                self.last_error = ""
                self._notify_token_updated()
                return True
        except Exception:
            await self.reset_session()
        return False

    async def ensure_authenticated(self, force: bool = False) -> bool:
        now = time.time()
        needs_refresh = force or (not self.token) or (self.token_expires_at > 0 and now >= self.token_expires_at - 120)
        if not needs_refresh:
            return True

        if self.refresh_token and not force:
            if await self.refresh_access_token():
                return True

        if self.username and self.password:
            if force and (now - self._last_relogin_attempt < 15):
                return bool(self.token)
            self._last_relogin_attempt = now
            ok, _ = await self.login(self.username, self.password)
            return ok

        return bool(self.token)

    @staticmethod
    def _looks_like_auth_failure(status: int, data: Any) -> bool:
        if status in (401, 403):
            return True
        if not isinstance(data, dict):
            return False
        code = data.get("code")
        if code in (0, 200, "0", "200"):
            return False
        msg = str(data.get("msg") or data.get("message") or "").lower()
        if any(k in msg for k in ("token", "login", "auth", "expire", "unauthor", "session")):
            return True
        return data.get("data") is None and code is not None

    async def _post_authed(self, endpoint: str, extra: Dict[str, Any], timeout_sec: float = 6.0) -> Tuple[int, Any]:
        await self.ensure_authenticated(force=False)
        url = f"{BASE_URL}/{endpoint}"
        req_timeout = aiohttp.ClientTimeout(total=timeout_sec, connect=3.0, sock_read=4.5)

        for attempt in range(2):
            body = self._signed_payload(extra)
            try:
                session = await self._get_session()
                async with session.post(url, json=body, headers=self._headers(with_auth=True), timeout=req_timeout) as resp:
                    status = resp.status
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        data = {"raw": await resp.text()}
            except Exception as exc:
                await self.reset_session()
                return 0, {"msg": f"Timeout/Net: {exc}"}

            if attempt == 0 and self._looks_like_auth_failure(status, data):
                if await self.ensure_authenticated(force=True):
                    continue
            return status, data

        return 0, {}

    async def get_balance(self) -> Tuple[bool, float, str]:
        if not self.token and not (self.username and self.password):
            return False, 0.0, "Not logged in."

        _, data = await self._post_authed("GetBalance", {}, timeout_sec=7.0)
        amount = self._extract_balance(data)
        if amount is not None:
            return True, amount, "OK"
        msg = str(data.get("msg") or data) if isinstance(data, dict) else str(data)
        return False, 0.0, msg

    @staticmethod
    def _extract_balance(data: Dict[str, Any]) -> Optional[float]:
        if not isinstance(data, dict):
            return None
        d = data.get("data")
        if isinstance(d, dict):
            for key in ("amount", "balance", "money", "coin"):
                if key in d and d[key] is not None:
                    try:
                        return float(d[key])
                    except (ValueError, TypeError):
                        pass
        for key in ("amount", "balance"):
            if key in data and data[key] is not None:
                try:
                    return float(data[key])
                except (ValueError, TypeError):
                    pass
        return None

    @staticmethod
    def _extract_issue_from_data(data: Any) -> Optional[str]:
        if isinstance(data, dict):
            d1 = data.get("data")
            d2 = d1.get("data") if isinstance(d1, dict) else None
            for container in (d2, d1, data):
                if isinstance(container, dict):
                    for key in ("issueNumber", "issuenumber", "issue", "period"):
                        if container.get(key):
                            return str(container[key])
        return None

    @staticmethod
    def _extract_rows_from_data(data: Any) -> List[Any]:
        rows: List[Any] = []
        if isinstance(data, dict):
            d1 = data.get("data")
            if isinstance(d1, dict):
                if isinstance(d1.get("gameslist"), list):
                    rows = d1["gameslist"]
                elif isinstance(d1.get("list"), list):
                    rows = d1["list"]
                else:
                    d2 = d1.get("data")
                    if isinstance(d2, dict) and isinstance(d2.get("gameslist"), list):
                        rows = d2["gameslist"]
                    elif isinstance(d2, dict) and isinstance(d2.get("list"), list):
                        rows = d2["list"]
            elif isinstance(data.get("gameslist"), list):
                rows = data["gameslist"]
            elif isinstance(data.get("list"), list):
                rows = data["list"]
        return rows

    @staticmethod
    def _normalize_rows(rows: List[Any]) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            issue = str(row.get("issueNumber") or row.get("issuenumber") or row.get("issue") or "")
            raw_num = row.get("number")
            raw_prem = row.get("premium")
            if raw_num is None:
                raw_num = raw_prem or row.get("result")
            if issue and raw_num is not None:
                try:
                    digit = int(str(raw_num).strip()[-1])
                    prem_digits = "".join(ch for ch in str(raw_prem or "") if ch.isdigit())
                    if not prem_digits:
                        prem_digits = str(digit)
                    prem_5 = prem_digits[-5:].zfill(5)
                    normalized.append({
                        "issue": issue,
                        "number": digit,
                        "bs": digit_to_bs(digit),
                        "premium": prem_5,
                    })
                except (ValueError, IndexError):
                    continue
        return normalized

    async def get_game_issue(self, type_id: int = 13, game_mode: str = "TRX") -> Tuple[bool, str, str]:
        mode = game_mode.upper()
        endpoints = (
            ("GetTRXGameIssue", "GetGameIssue")
            if mode == "TRX"
            else ("GetGameIssue", "GetTRXGameIssue")
        )
        last_msg = ""
        for ep in endpoints:
            _, data = await self._post_authed(ep, {"typeId": type_id}, timeout_sec=5.5)
            issue = self._extract_issue_from_data(data)
            if issue:
                return True, issue, "OK"
            last_msg = str(data.get("msg") or data) if isinstance(data, dict) else str(data)
        return False, "", last_msg

    async def get_history_list(
        self,
        type_id: int = 13,
        page_size: int = 10,
        game_mode: str = "TRX",
    ) -> List[Dict[str, Any]]:
        mode = game_mode.upper()
        endpoints = (
            ("GetTRXNoaverageEmerdList", "GetNoaverageEmerdList")
            if mode == "TRX"
            else ("GetNoaverageEmerdList", "GetTRXNoaverageEmerdList")
        )
        last_status = 0
        last_msg = ""

        for ep in endpoints:
            status, data = await self._post_authed(
                ep,
                {"pageSize": page_size, "pageNo": 1, "typeId": type_id},
                timeout_sec=5.5,
            )
            last_status = status
            rows = self._extract_rows_from_data(data)
            if rows:
                self.last_error = ""
                return self._normalize_rows(rows)
            last_msg = data.get("msg") if isinstance(data, dict) else str(data)

        self.last_error = f"HTTP {last_status}: {last_msg or 'empty list'}"
        return []

    @staticmethod
    def _split_chip_and_count(total_amount: int) -> Tuple[int, int]:
        """Match site chips (100000, 10000, 1000, 100) with exact betCount."""
        amt = max(100, int(total_amount))
        for chip in ALLOWED_CHIPS:
            if amt >= chip and amt % chip == 0:
                return chip, amt // chip
        return 100, max(1, amt // 100)

    async def place_bet(
        self,
        issue_number: str,
        side: str,
        amount: int,
        type_id: int = 13,
        game_type: int = 2,
        bet_count: Optional[int] = None,
        game_mode: str = "TRX",
    ) -> Tuple[bool, str]:
        if not self.token and not (self.username and self.password):
            return False, "Not logged in."

        if bet_count is not None:
            chip_amount = int(amount)
            computed_count = max(1, int(bet_count))
        else:
            chip_amount, computed_count = self._split_chip_and_count(int(amount))

        mode = game_mode.upper()
        endpoints = (
            ("GameTRXBetting", "GameBetting")
            if mode == "TRX"
            else ("GameBetting", "GameTRXBetting")
        )

        async with self._bet_lock:
            await self.ensure_authenticated(force=False)
            select_type = 13 if side.upper() == "B" else 14
            last_msg = ""
            req_timeout = aiohttp.ClientTimeout(total=7.0, connect=3.0)

            for ep in endpoints:
                url = f"{BASE_URL}/{ep}"
                body = self._signed_payload({
                    "typeId": type_id,
                    "issuenumber": str(issue_number),
                    "amount": int(chip_amount),
                    "betCount": int(computed_count),
                    "gameType": game_type,
                    "selectType": select_type,
                })

                try:
                    session = await self._get_session()
                    async with session.post(url, json=body, headers=self._headers(with_auth=True), timeout=req_timeout) as resp:
                        try:
                            data = await resp.json(content_type=None)
                        except Exception:
                            data = {"raw": await resp.text()}
                except Exception as exc:
                    await self.reset_session()
                    last_msg = f"Timeout/Net: {exc}"
                    continue

                code = data.get("code") if isinstance(data, dict) else None
                msg = str((data.get("msg") or data.get("message") or data)) if isinstance(data, dict) else str(data)
                last_msg = msg
                ok = code in (0, 200, "0", "200") or "success" in msg.lower()
                if ok:
                    return True, msg
                if "do not resubmit" in msg.lower() or "amount" in msg.lower():
                    return False, msg

            return False, last_msg
