import hashlib
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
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


def digit_to_bs(digit: int) -> str:
    """0-4 -> S (Small), 5-9 -> B (Big)."""
    return "B" if int(digit) >= 5 else "S"


def make_random_hex() -> str:
    return uuid.uuid4().hex


def make_timestamp() -> int:
    return int(time.time())


def build_sign_object(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Replicates Xfe(e) in 6win598 frontend:
    sort keys alphabetically, exclude empty string/None and excluded keys.
    """
    filtered: Dict[str, Any] = {}
    for k in sorted(payload.keys()):
        if k in EXCLUDED_SIGN_KEYS:
            continue
        v = payload[k]
        if v is not None and v != "":
            filtered[k] = v
    return filtered


def build_signature(payload: Dict[str, Any], secret_key: str = "") -> str:
    """
    Computes uppercase MD5 over compact JSON of filtered sorted keys.
    """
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
        self.username: Optional[str] = None
        self.device_id: str = DEFAULT_DEVICE_ID
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _headers(self, with_auth: bool = True) -> Dict[str, str]:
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
        if with_auth and self.token:
            auth_val = self.token if self.token.startswith("Bearer ") else f"Bearer {self.token}"
            headers["authorization"] = auth_val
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

    async def login(self, username: str, password: str, device_id: Optional[str] = None) -> Tuple[bool, str]:
        self.username = username.strip()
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

        session = await self._get_session()
        url = f"{BASE_URL}/Login"
        async with session.post(url, json=body, headers=self._headers(with_auth=False), timeout=20) as resp:
            data = await resp.json(content_type=None)

        token = self._extract_token(data)
        if token:
            self.token = token
            return True, "Login successful."

        msg = data.get("msg") or data.get("message") or str(data)
        return False, f"Login failed: {msg}"

    @staticmethod
    def _extract_token(data: Dict[str, Any]) -> Optional[str]:
        if not isinstance(data, dict):
            return None
        d = data.get("data")
        if isinstance(d, dict):
            for key in ("token", "accessToken", "tokenCode", "jwtToken", "Authorization"):
                if d.get(key):
                    return str(d[key])
        for key in ("token", "accessToken", "data"):
            val = data.get(key)
            if isinstance(val, str) and len(val) > 20:
                return val
        return None

    async def get_balance(self) -> Tuple[bool, float, str]:
        if not self.token:
            return False, 0.0, "Not logged in."

        body = self._signed_payload({})
        session = await self._get_session()
        url = f"{BASE_URL}/GetBalance"
        async with session.post(url, json=body, headers=self._headers(with_auth=True), timeout=20) as resp:
            data = await resp.json(content_type=None)

        amount = self._extract_balance(data)
        if amount is not None:
            return True, amount, "OK"
        return False, 0.0, str(data.get("msg") or data)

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

    async def get_game_issue(self, type_id: int = 13) -> Tuple[bool, str, str]:
        body = self._signed_payload({"typeId": type_id})
        session = await self._get_session()
        url = f"{BASE_URL}/GetTRXGameIssue"
        async with session.post(url, json=body, headers=self._headers(with_auth=bool(self.token)), timeout=20) as resp:
            data = await resp.json(content_type=None)

        d = data.get("data") if isinstance(data, dict) else None
        if isinstance(d, dict):
            for key in ("issueNumber", "issuenumber", "issue", "period"):
                if d.get(key):
                    return True, str(d[key]), "OK"
        return False, "", str(data.get("msg") or data)

    async def get_history_list(self, type_id: int = 13, page_size: int = 10) -> List[Dict[str, Any]]:
        body = self._signed_payload({
            "pageSize": page_size,
            "pageNo": 1,
            "typeId": type_id,
        })
        session = await self._get_session()
        url = f"{BASE_URL}/GetTRXNoaverageEmerdList"
        async with session.post(url, json=body, headers=self._headers(with_auth=bool(self.token)), timeout=20) as resp:
            data = await resp.json(content_type=None)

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

        normalized: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            issue = str(row.get("issueNumber") or row.get("issuenumber") or row.get("issue") or "")
            raw_num = row.get("number")
            if raw_num is None:
                raw_num = row.get("premium") or row.get("result")
            if issue and raw_num is not None:
                try:
                    digit = int(str(raw_num).strip()[-1])
                    normalized.append({
                        "issue": issue,
                        "number": digit,
                        "bs": digit_to_bs(digit),
                    })
                except (ValueError, IndexError):
                    continue
        return normalized

    async def place_bet(
        self,
        issue_number: str,
        side: str,
        amount: int,
        type_id: int = 13,
        game_type: int = 2,
    ) -> Tuple[bool, str]:
        if not self.token:
            return False, "Not logged in."

        select_type = 13 if side.upper() == "B" else 14
        body = self._signed_payload({
            "typeId": type_id,
            "issuenumber": str(issue_number),
            "amount": int(amount),
            "betCount": int(amount),
            "gameType": game_type,
            "selectType": select_type,
        })

        session = await self._get_session()
        url = f"{BASE_URL}/GameTRXBetting"
        async with session.post(url, json=body, headers=self._headers(with_auth=True), timeout=20) as resp:
            data = await resp.json(content_type=None)

        code = data.get("code") if isinstance(data, dict) else None
        msg = str((data.get("msg") or data.get("message") or data)) if isinstance(data, dict) else str(data)
        ok = code in (0, 200, "0", "200") or "success" in msg.lower()
        return ok, msg
