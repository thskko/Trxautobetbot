import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple
import aiohttp

DEFAULT_BASE_URL = "https://6lotteryapi.com"
DEFAULT_ORIGIN = "https://6win343.com"
EXCLUDED_SIGN_KEYS = {"signature", "track", "xosoBettingData"}


def _digit_to_bs(digit: int) -> str:
    return "B" if int(digit) % 10 >= 5 else "S"


def _extract_digit_and_premium(row: Dict[str, Any]) -> Tuple[Optional[int], str]:
    premium_keys = ("premium", "hash", "blockHash", "resultHash", "trxHash", "numberStr")
    premium_val = ""
    for k in premium_keys:
        v = row.get(k)
        if v is not None and str(v).strip():
            premium_val = str(v).strip()
            break

    num_keys = ("number", "num", "openNum", "result", "value", "code")
    for k in num_keys:
        v = row.get(k)
        if v is not None and str(v).strip() != "":
            s = "".join(ch for ch in str(v).strip() if ch.isdigit())
            if s:
                return int(s[-1]) % 10, premium_val

    if premium_val:
        digits_only = "".join(ch for ch in premium_val if ch.isdigit())
        if digits_only:
            return int(digits_only[-1]) % 10, premium_val

    return None, premium_val


def _extract_issue(row: Dict[str, Any]) -> str:
    for k in ("issueNumber", "issue", "period", "expect", "roundNo", "gameIssue", "id"):
        v = row.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _build_trx_1min_full_issue(suffix_str: str) -> str:
    clean = "".join(ch for ch in str(suffix_str or "") if ch.isdigit())
    if not clean:
        return ""
    if len(clean) >= 15:
        return clean

    now_utc = datetime.now(timezone.utc)
    est_round = now_utc.hour * 60 + now_utc.minute + 1  # 1..1440

    if len(clean) == 4:
        round_num = int(clean)
        date_dt = now_utc
        if round_num > 1380 and est_round < 60:
            date_dt = now_utc - timedelta(days=1)
        elif round_num < 60 and est_round > 1380:
            date_dt = now_utc + timedelta(days=1)
        return f"{date_dt.strftime('%Y%m%d')}10301{round_num:04d}"

    suf_val = int(clean[-3:])
    best_round = est_round
    best_diff = 999999
    best_date = now_utc

    for day_offset in (-1, 0, 1):
        cand_date = now_utc + timedelta(days=day_offset)
        for thousands in (0, 1000):
            cand_round = thousands + suf_val
            if 1 <= cand_round <= 1440:
                diff = abs((day_offset * 1440 + cand_round) - est_round)
                if diff < best_diff:
                    best_diff = diff
                    best_round = cand_round
                    best_date = cand_date

    return f"{best_date.strftime('%Y%m%d')}10301{best_round:04d}"


def _build_sorted_sign_obj(raw_payload: Dict[str, Any], language: int = 7) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    t: Dict[str, Any] = {
        k: v for k, v in raw_payload.items()
        if k not in ("signature", "timestamp")
    }
    t["language"] = int(language)
    t["random"] = uuid.uuid4().hex

    sorted_obj: Dict[str, Any] = {}
    for key in sorted(t.keys()):
        val = t[key]
        if val is not None and val != "" and key not in EXCLUDED_SIGN_KEYS:
            sorted_obj[key] = 0 if val == 0 else val

    return t, sorted_obj


def _sign_payload(raw_payload: Dict[str, Any], language: int = 7) -> Dict[str, Any]:
    t, sorted_obj = _build_sorted_sign_obj(raw_payload, language=language)
    compact_json = json.dumps(sorted_obj, separators=(",", ":"), ensure_ascii=False)

    prefix = os.getenv("SIGN_PREFIX", "")
    suffix = os.getenv("SIGN_SUFFIX", "")
    sign_mode = os.getenv("SIGN_MODE", "md5_json").strip().lower()

    if sign_mode == "kv_md5":
        kv_str = "&".join(f"{k}={v}" for k, v in sorted_obj.items())
        raw_to_hash = f"{prefix}{kv_str}{suffix}"
    else:
        raw_to_hash = f"{prefix}{compact_json}{suffix}"

    sig = hashlib.md5(raw_to_hash.encode("utf-8")).hexdigest().upper()
    t["signature"] = sig
    t["timestamp"] = int(time.time())
    return t


class SixLotteryClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        origin_url: str = DEFAULT_ORIGIN,
        timeout_sec: float = 6.0,
    ) -> None:
        env_origin = (os.getenv("SITE_ORIGIN") or os.getenv("ORIGIN_URL") or "").strip()
        self.base_url = (os.getenv("API_BASE_URL") or base_url or DEFAULT_BASE_URL).rstrip("/")
        self.origin_url = (env_origin or origin_url or DEFAULT_ORIGIN).rstrip("/")
        self.timeout_sec = timeout_sec
        self._session: Optional[aiohttp.ClientSession] = None
        self._relogin_lock = asyncio.Lock()

        self.username: str = ""
        self.password: str = ""
        self.token: str = ""
        self.refresh_token: str = ""
        self.token_expires_at: float = 0.0
        self.last_error: str = ""
        self.last_status_code: int = 0
        self.on_token_updated: Optional[Callable[["SixLotteryClient"], None]] = None

    def set_credentials(self, username: str, password: str) -> None:
        self.username = (username or "").strip()
        self.password = (password or "").strip()

    def clear_auth(self) -> None:
        self.token = ""
        self.refresh_token = ""
        self.token_expires_at = 0.0

    def apply_token_bundle(
        self,
        token: str,
        refresh_token: str = "",
        expires_at: float = 0.0,
    ) -> None:
        if token:
            self.token = token.strip()
        if refresh_token:
            self.refresh_token = refresh_token.strip()
        if expires_at:
            self.token_expires_at = expires_at

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(
                total=self.timeout_sec,
                connect=min(3.5, self.timeout_sec),
                sock_read=self.timeout_sec,
            )
            connector = aiohttp.TCPConnector(limit=10, ttl_dns_cache=60)
            self._session = aiohttp.ClientSession(timeout=timeout, connector=connector)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            try:
                await self._session.close()
            except Exception:
                pass
        self._session = None

    async def reset_session(self) -> None:
        await self.close()

    def _headers(self) -> Dict[str, str]:
        origin = self.origin_url
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": origin,
            "Referer": f"{origin}/",
            "Ar-Origin": origin,
            "X-App-Type": "H5",
            "Sec-Ch-Ua": '"Chromium";v="137", "Not/A)Brand";v="24"',
            "Sec-Ch-Ua-Mobile": "?1",
            "Sec-Ch-Ua-Platform": '"Android"',
            "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36",
        }
        if self.token:
            raw_tok = self.token.strip()
            bearer = raw_tok if raw_tok.lower().startswith("bearer ") else f"Bearer {raw_tok}"
            headers["Authorization"] = bearer
            headers["token"] = raw_tok.removeprefix("Bearer ").removeprefix("bearer ").strip()
        return headers

    @staticmethod
    def _is_auth_failure(status_code: int, text: str) -> bool:
        low = (text or "").lower()
        return (
            status_code in (401, 403)
            or "no operation permission" in low
            or '"code":4' in low
        )

    async def _auto_relogin(self) -> bool:
        if not self.username or not self.password:
            print("[AUTH_401] Cannot auto-relogin: no saved username/password.", flush=True)
            return False
        async with self._relogin_lock:
            print(f"[AUTH_401] Session invalid/expired. Re-logging in user={self.username}...", flush=True)
            ok, msg = await self.login(self.username, self.password)
            print(f"[AUTH_401] Re-login result ok={ok} msg={msg!r}", flush=True)
            return ok

    async def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        max_retries: int = 0,
    ) -> Tuple[bool, Dict[str, Any], str]:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        last_err = ""

        for attempt in range(max_retries + 1):
            try:
                session = await self._get_session()
                async with session.request(
                    method=method.upper(),
                    url=url,
                    json=payload,
                    params=params,
                    headers=self._headers(),
                ) as resp:
                    self.last_status_code = resp.status
                    raw_text = await resp.text()
                    if resp.status == 429:
                        self.last_error = "HTTP 429 Too Many Requests"
                        return False, {}, self.last_error
                    if resp.status >= 400:
                        last_err = f"HTTP {resp.status}: {raw_text[:120]}"
                        self.last_error = last_err
                        if attempt < max_retries:
                            await asyncio.sleep(0.25)
                            continue
                        return False, {}, last_err

                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        last_err = f"Non-JSON response: {raw_text[:120]}"
                        self.last_error = last_err
                        return False, {}, last_err

                    if not isinstance(data, dict):
                        data = {"raw": data}
                    self.last_error = ""
                    return True, data, ""
            except asyncio.TimeoutError:
                last_err = f"Timeout ({self.timeout_sec}s) on {path}"
                self.last_error = last_err
                await self.close()
                if attempt < max_retries:
                    await asyncio.sleep(0.2)
                    continue
                return False, {}, last_err
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                self.last_error = last_err
                await self.close()
                if attempt < max_retries:
                    await asyncio.sleep(0.2)
                    continue
                return False, {}, last_err

        return False, {}, last_err or "Request failed"

    async def login(self, username: str, password: str) -> Tuple[bool, str]:
        self.set_credentials(username, password)
        base_fields = {
            "username": self.username,
            "pwd": self.password,
            "phonetype": 1,
            "logintype": "mobile",
            "packId": "",
            "deviceId": uuid.uuid4().hex,
            "pixelId": "",
            "fbcId": "",
            "fbc": "",
            "fbp": "",
            "adId": "",
        }
        candidates = [
            ("/api/webapi/Login", _sign_payload(base_fields)),
            ("/api/webapi/login", _sign_payload(base_fields)),
        ]
        last_msg = "Login failed"

        for path, body in candidates:
            ok, data, err = await self._request_json("POST", path, payload=body, max_retries=0)
            if not ok:
                last_msg = err
                if "429" in err:
                    break
                continue

            code = data.get("code")
            msg = str(data.get("msg") or data.get("message") or "")
            payload_data = data.get("data") if isinstance(data.get("data"), dict) else data

            token = (
                payload_data.get("token")
                or payload_data.get("accessToken")
                or payload_data.get("authToken")
                or data.get("token")
                or ""
            )
            if code in (0, 200, "0", "200") or token:
                if token:
                    self.token = str(token).strip()
                    self.refresh_token = str(payload_data.get("refreshToken") or "").strip()
                    self.token_expires_at = time.time() + 1500.0
                    if self.on_token_updated:
                        self.on_token_updated(self)
                self.last_error = ""
                return True, "Login OK"

            last_msg = msg or f"Code {code}"

        self.last_error = last_msg
        return False, last_msg

    async def ensure_authenticated(self, force: bool = False) -> bool:
        if "429" in str(self.last_error):
            return False
        if not force and self.token and (self.token_expires_at == 0.0 or time.time() < self.token_expires_at - 60):
            return True
        if not self.username or not self.password:
            return bool(self.token)
        ok, _ = await self.login(self.username, self.password)
        return ok

    async def get_history(
        self,
        type_id: int,
        page_no: int = 1,
        page_size: int = 20,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        path = "/api/webapi/GetTRXNoaverageEmerdList" if int(type_id) == 13 else "/api/webapi/GetNoaverageEmerdList"
        payload = _sign_payload({
            "typeId": int(type_id),
            "pageNo": int(page_no),
            "pageSize": int(page_size),
        })
        ok, data, err = await self._request_json("POST", path, payload=payload, max_retries=0)
        code = data.get("code") if isinstance(data, dict) else None
        msg = str(data.get("msg") or data.get("message") or "") if isinstance(data, dict) else ""

        rows: List[Dict[str, Any]] = []
        if ok and isinstance(data, dict):
            container = data.get("data")
            if isinstance(container, dict):
                for key in ("list", "rows", "records", "dataList", "gameIssueList"):
                    if isinstance(container.get(key), list):
                        rows = [r for r in container[key] if isinstance(r, dict)]
                        break
            elif isinstance(container, list):
                rows = [r for r in container if isinstance(r, dict)]

        print(
            f"[HIST_DEBUG] typeId={type_id} path={path} ok={ok} code={code} msg={msg!r} rows_len={len(rows)} err={err!r}",
            flush=True,
        )

        parsed: List[Dict[str, Any]] = []
        for row in rows:
            issue = _extract_issue(row)
            digit, premium = _extract_digit_and_premium(row)
            if issue and digit is not None:
                parsed.append({
                    "issue": issue,
                    "number": digit,
                    "bs": _digit_to_bs(digit),
                    "premium": premium,
                })

        if parsed:
            self.last_error = ""
            return True, parsed, ""

        last_err = err or msg or f"Empty history (code={code})"
        self.last_error = last_err
        return False, [], last_err

    async def get_history_list(
        self,
        type_id: int,
        page_size: int = 20,
        game_mode: str = "",
    ) -> List[Dict[str, Any]]:
        _, items, _ = await self.get_history(type_id=type_id, page_no=1, page_size=page_size)
        return items

    async def get_balance(self, _retry: bool = False) -> Tuple[bool, float, str]:
        if not self.token and self.username and self.password:
            await self.ensure_authenticated(force=True)

        for path in ("/api/webapi/GetUserAmount", "/api/webapi/getUserAmount"):
            ok, data, err = await self._request_json("POST", path, payload=_sign_payload({}), max_retries=0)
            if not ok:
                if not _retry and self._is_auth_failure(self.last_status_code, err):
                    if await self._auto_relogin():
                        return await self.get_balance(_retry=True)
                continue
            payload_data = data.get("data") if isinstance(data.get("data"), dict) else data
            for key in ("amount", "balance", "money", "userAmount"):
                val = payload_data.get(key) if isinstance(data, dict) and isinstance(payload_data, dict) else None
                if val is not None:
                    try:
                        return True, float(str(val).replace(",", "")), ""
                    except ValueError:
                        pass
            msg = str(data.get("msg") or data.get("message") or "Balance field missing")
            if "frequent" in msg.lower():
                self.last_error = "HTTP 429 Too Many Requests"
            return False, 0.0, msg

        return False, 0.0, self.last_error or "Balance fetch failed"

    async def place_bet(
        self,
        type_id: int,
        issue_number: str,
        side: str,
        amount: int,
        mode: str = "REAL",
        _retry: bool = False,
    ) -> Tuple[bool, str]:
        if not self.token:
            ok_auth = await self.ensure_authenticated(force=True)
            if not ok_auth:
                return False, self.last_error or "Not authenticated"

        resolved_issue = (
            _build_trx_1min_full_issue(issue_number)
            if int(type_id) == 13
            else str(issue_number).strip()
        )
        total_amount = max(1, int(amount))
        base_unit = 100
        if total_amount % base_unit == 0:
            api_amount = base_unit
            bet_count = max(1, total_amount // base_unit)
        else:
            api_amount = total_amount
            bet_count = 1

        select_type = 13 if str(side).upper() == "B" else 14
        payload = _sign_payload({
            "typeId": int(type_id),
            "issuenumber": str(resolved_issue),
            "amount": api_amount,
            "betCount": bet_count,
            "gameType": 2,
            "selectType": select_type,
        })

        bet_timeout = aiohttp.ClientTimeout(total=3.5, connect=2.0, sock_read=3.0)
        bet_path = "/api/webapi/GameTRXBetting" if int(type_id) == 13 else "/api/webapi/GameBetting"
        url = f"{self.base_url}{bet_path}"
        ok = False
        code: Any = None
        msg = ""
        err = ""
        status_code = 0

        try:
            session = await self._get_session()
            async with session.post(
                url,
                json=payload,
                headers=self._headers(),
                timeout=bet_timeout,
            ) as resp:
                status_code = resp.status
                self.last_status_code = resp.status
                raw_text = await resp.text()
                if resp.status == 429:
                    err = "HTTP 429 Too Many Requests"
                    self.last_error = err
                elif resp.status >= 400:
                    err = f"HTTP {resp.status}: {raw_text[:120]}"
                    self.last_error = err
                else:
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        err = f"Non-JSON response: {raw_text[:120]}"
                        self.last_error = err
                    else:
                        if isinstance(data, dict):
                            code = data.get("code")
                            msg = str(data.get("msg") or data.get("message") or "")
                        self.last_error = ""
                        ok = True
        except asyncio.TimeoutError:
            err = "Bet timeout (3.5s)"
            self.last_error = err
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.last_error = err

        print(
            f"[BET_DEBUG] mode={mode} path={bet_path} typeId={type_id} issue={resolved_issue} raw_issue={issue_number} side={side} selectType={select_type} total_amt={total_amount} api_amt={api_amount} betCount={bet_count} ok={ok} code={code} msg={msg!r} err={err!r}",
            flush=True,
        )

        if not _retry and self._is_auth_failure(status_code, f"{err} {msg}"):
            if await self._auto_relogin():
                return await self.place_bet(
                    type_id=type_id,
                    issue_number=issue_number,
                    side=side,
                    amount=amount,
                    mode=mode,
                    _retry=True,
                )

        if ok and code in (0, 200, "0", "200"):
            return True, msg or "Bet placed"

        combined_msg = err or msg or f"Bet rejected (code={code})"
        return False, combined_msg
