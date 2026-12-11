import asyncio
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import web
from telegram import (
    Bot,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telethon import TelegramClient, events
from telethon.sessions import StringSession

from api_client import SixLotteryClient

E_WIN = "\u2705"
E_LOSS = "\u274c"
E_CELEB = "\U0001f389"
E_TARGET = "\U0001f3af"
E_MONEY = "\U0001f4b0"
E_WAIT = "\u23f3"
E_WARN = "\u26a0\ufe0f"
E_INFO = "\U0001f4ca"
E_GAME = "\U0001f3ae"
E_ROBOT = "\U0001f916"
E_SIGNAL = "\U0001f4e1"
E_CHART = "\U0001f4c8"
E_PIN = "\U0001f4cd"
E_CASH = "\U0001f4b5"
E_BRICK = "\U0001f9f1"
E_BRIEFCASE = "\U0001f4bc"
E_STOP = "\u23f9"

WINGO_TYPE_ID = 30
TRX_TYPE_ID = 13
WINGO_POLL_INTERVAL = float(os.getenv("WINGO_POLL_INTERVAL", os.getenv("POLL_INTERVAL", "1.0")))
BET_DELAY_SEC = max(0.0, float(os.getenv("BET_DELAY_SEC", "3.0")))
TRX_WEBHOOK_SECRET = os.getenv("TRX_WEBHOOK_SECRET", "change-me-secret").strip()
TRX_SIGNAL_MAX_AGE_SEC = float(os.getenv("TRX_SIGNAL_MAX_AGE_SEC", "45.0"))
BALANCE_CACHE_TTL = float(os.getenv("BALANCE_CACHE_TTL", "45.0"))

DEFAULT_ACTIVE_GAME = (os.getenv("DEFAULT_ACTIVE_GAME", "TRX") or "TRX").strip().upper()
if DEFAULT_ACTIVE_GAME not in ("WINGO", "TRX"):
    DEFAULT_ACTIVE_GAME = "TRX"

AUTO_START_BET = (os.getenv("AUTO_START_BET", "0") or "0").strip().lower() in ("1", "true", "yes", "on")
DEFAULT_MODE = (os.getenv("DEFAULT_MODE", "VIRTUAL") or "VIRTUAL").strip().upper()
if DEFAULT_MODE not in ("REAL", "VIRTUAL"):
    DEFAULT_MODE = "VIRTUAL"

BOT_USERNAME = (os.getenv("BOT_USERNAME", "") or "").strip()
BOT_PASSWORD = (os.getenv("BOT_PASSWORD", "") or "").strip()

# Telethon Userbot Listener Config (ROCK STAR VIP PARADISE -> Mistake 51 Area / Pioneer Plus V2.0)
TG_API_ID = int(os.getenv("TG_API_ID", "27943128"))
TG_API_HASH = os.getenv("TG_API_HASH", "a4dcdb49ffb0a13a30e6060a73205").strip()
TG_SESSION_STRING = os.getenv(
    "TG_SESSION_STRING",
    "1BVtsOHUBu14qUdrvm-ox9anHNYBzrgtitLj3mqvwhG-kOYN4leYMcZzX3u7ROBkqLK3vcXeQPrUdcWK6o5OFHaaOcEAW6faAPGzeQuBji6P0v5xsZ-7Q0vI4ABbyJPkVec9HHztlvdyi7jCOq5Lvw8RZF28QLyKXDtovaZvXQSejZTC8g8dcELp4cqLT9TyyN7APCHcQ-HMDRaLqzftOKP_oPzz7S93Lj0n-TpioKXXVWedgLKH_t1C-zg-AgjI9p0yHPT64d7RLSyLQyCPe4VA-lGOkRjRYL5Y33LVaoVmoslGffbDz5_rify73nLrEUzQfMJPrWxG1aJay4sMz2uvSQ67DBeg=",
).strip()
TRX_SOURCE_CHANNEL_ID = int(os.getenv("TRX_SOURCE_CHANNEL_ID", "-1003275175053"))

MISTAKE_TOPIC_ID = int(os.getenv("TRX_MISTAKE_TOPIC_ID", os.getenv("TRX_TARGET_TOPIC_ID", "886107")))
PIONEER_TOPIC_ID = int(os.getenv("TRX_PIONEER_TOPIC_ID", "886109"))

TRX_SIGNAL_SOURCES: Dict[str, Dict[str, Any]] = {
    "mistake": {
        "short": "MISTAKE",
        "label": "Mistake 51 Area V2.0",
        "topic_id": MISTAKE_TOPIC_ID,
    },
    "pioneer": {
        "short": "PIONEER",
        "label": "Pioneer Plus V2.0",
        "topic_id": PIONEER_TOPIC_ID,
    },
}

DEFAULT_TRX_SOURCE = (os.getenv("DEFAULT_TRX_SOURCE", "mistake") or "mistake").strip().lower()
if DEFAULT_TRX_SOURCE not in TRX_SIGNAL_SOURCES:
    DEFAULT_TRX_SOURCE = "mistake"

TRX_SIGNAL_RE = re.compile(
    r"\btrx\b[^\d]*(\d+)\b.*?\b(big|small|b|s)\b",
    re.IGNORECASE | re.DOTALL,
)
TRX_WIN_RE = re.compile(r"\bwin\b", re.IGNORECASE)

# 4 Blocks x 3 Steps (1 + 2 + 4 + 8 = 15 blocks divisor; 1 + 2 + 4 = 7 steps divisor => 15 * 7 = 105)
DEFAULT_BLOCK_STEPS: List[List[int]] = [
    [100, 200, 400],
    [200, 400, 800],
    [400, 800, 1600],
    [800, 1600, 3200],
]
MAX_BLOCK_INDEX: int = len(DEFAULT_BLOCK_STEPS) - 1  # 3 -> B4

RANGE_OPTIONS: Dict[str, Tuple[int, int]] = {
    "1-3": (1, 3),
    "2-4": (2, 4),
    "3-5": (3, 5),
    "4-6": (4, 6),
    "5-7": (5, 7),
}
REQUIRED_WINS_TO_ADVANCE_OR_RESET = 5
BLOCKS_TO_FLIP_DIRECTION = 2


def _parse_int_id(val: Optional[str]) -> Optional[int]:
    if not val:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


ADMIN_USER_ID = _parse_int_id(os.getenv("ADMIN_USER_ID"))
DEFAULT_CHAT_ID = _parse_int_id(os.getenv("DEFAULT_CHAT_ID"))
AUTO_BET_BOT_TOKEN = (
    os.getenv("AUTO_BET_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or ""
).strip()

WINGO_SIGNAL_BOT_TOKEN = (
    os.getenv("WINGO_SIGNAL_BOT_TOKEN")
    or os.getenv("SIGNAL_BOT_TOKEN")
    or AUTO_BET_BOT_TOKEN
).strip()

WINGO_SIGNAL_CHANNEL_ID = (
    _parse_int_id(os.getenv("WINGO_SIGNAL_CHANNEL_ID"))
    or _parse_int_id(os.getenv("SIGNAL_CHANNEL_ID"))
)


def _extract_topic_id(event: events.NewMessage.Event) -> Optional[int]:
    topic_id = getattr(event, "topic_id", None)
    if topic_id is not None:
        return int(topic_id)
    reply_to = getattr(event, "reply_to", None)
    if reply_to is not None:
        raw_tid = (
            getattr(reply_to, "forum_topic_id", None)
            or getattr(reply_to, "reply_to_top_id", None)
            or getattr(reply_to, "reply_to_msg_id", None)
        )
        if raw_tid is not None:
            return int(raw_tid)
    return None


def _parse_trx_signal_text(text: str) -> Optional[Tuple[str, str]]:
    if not text:
        return None
    m = TRX_SIGNAL_RE.search(text)
    if not m:
        return None
    suffix = m.group(1).strip()
    raw_side = m.group(2).strip().upper()
    side = "B" if raw_side in ("B", "BIG") else "S"
    return suffix, side


def _is_trx_win_message(text: str) -> bool:
    if not text:
        return False
    if _parse_trx_signal_text(text) is not None or "ထိုးရန်" in text:
        return False
    return bool(TRX_WIN_RE.search(text))


def _is_trx_waiting_message(text: str) -> bool:
    if not text:
        return False
    return "waiting for best signals" in text.lower()


def _compute_block_steps_from_balance(balance: float) -> List[List[int]]:
    """
    Double Martingale across 4 blocks (weights 1, 2, 4, 8 -> sum 15)
    and 3 steps per block (mults 1, 2, 4 -> sum 7).
    Total divisor = 15 * 7 = 105. Base unit X = k * 100 where k = max(1, int(balance // 10500)).
    """
    if balance < 10500:
        return [row[:] for row in DEFAULT_BLOCK_STEPS]

    k = max(1, int(balance // 10500))
    base_x = k * 100
    block_weights = [1, 2, 4, 8]
    step_mults = [1, 2, 4]

    result: List[List[int]] = []
    for bw in block_weights:
        block_x = base_x * bw
        row = [int(block_x * m) for m in step_mults]
        result.append(row)
    return result


class BotState:
    def __init__(self) -> None:
        self.client = SixLotteryClient()
        self.poll_lock = asyncio.Lock()

        self.active_game: str = DEFAULT_ACTIVE_GAME  # "WINGO" or "TRX"
        self.trx_signal_source: str = DEFAULT_TRX_SOURCE  # "mistake" or "pioneer"
        self.signal_on: bool = True
        self.auto_bet_on: bool = AUTO_START_BET
        self.mode: str = DEFAULT_MODE
        self.bet_direction: str = "FOLLOW"
        self.auto_flip_2blocks: bool = True  # Toggle: auto-flip direction after 2 lost blocks + 5 wins
        self.b0_gate_on: bool = True  # Toggle: enforce B0 wait-for-5-wins gate in REAL mode
        self.mode_menu_open: bool = False
        self.range_menu_open: bool = False

        self.virtual_balance: float = 10_000_000.0
        self.real_balance: float = 0.0
        self.cached_real_balance: Optional[float] = None
        self.cached_real_balance_at: float = 0.0
        self.last_rebalance_balance: float = 10_000_000.0

        # Split 50/50 state: controlled by user ON/OFF toggle
        self.reserved_balance: float = 0.0
        self.split_active: bool = False

        # Block 0 gate for REAL mode: starts False (B0); becomes True after 5 wins following loss up to level_max
        self.block_armed_by_loss: bool = False

        self.net_pnl: float = 0.0
        # Target balance amount: auto-stop when active_balance() >= target_balance
        self.target_balance: Optional[float] = None
        self.awaiting_target_amount: bool = False

        self.range_label: str = "2-4"
        self.level_min: int = 2
        self.level_max: int = 4
        self.current_level: int = 1
        self.rev_level: int = 1
        self.block_index: int = 0
        self.block_steps: List[List[int]] = [row[:] for row in DEFAULT_BLOCK_STEPS]

        self.waiting_for_5_wins: bool = False
        self.signal_win_streak: int = 0
        self.pending_block_target_after_5_wins: int = 0
        self.resume_b1_after_5_wins: bool = False
        self.consecutive_lost_blocks: int = 0
        self.flip_direction_on_next_block: bool = False

        self.block_wins_count: int = 0

        self.last_seen_issue: str = ""
        self.last_sent_signal_issue: str = ""
        self.pending_bet: Optional[Dict[str, Any]] = None
        self.pending_signal: Optional[Dict[str, Any]] = None

        # TRX external signal state (direct bet via place_bet, no history API)
        self.trx_win_queue: asyncio.Queue[float] = asyncio.Queue()
        self.trx_loss_queue: asyncio.Queue[float] = asyncio.Queue()
        self.trx_signal_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self.trx_armed_by_win: bool = False
        self.trx_has_active_signal: bool = False
        self.trx_last_signal_num: Optional[int] = None
        self.trx_open_bet: Optional[Dict[str, Any]] = None
        self.trx_open_step: Optional[Dict[str, Any]] = None
        self.trx_last_handled_key: str = ""
        self.telethon_connected: bool = False

        self.wins: int = 0
        self.losses: int = 0

        self.awaiting_username: bool = False
        self.awaiting_password: bool = False
        self.temp_username: str = ""
        self.chat_ids: set[int] = set()
        if ADMIN_USER_ID is not None:
            self.chat_ids.add(ADMIN_USER_ID)
        if DEFAULT_CHAT_ID is not None:
            self.chat_ids.add(DEFAULT_CHAT_ID)

        self.rate_limit_until: float = 0.0
        self.last_poll_at: float = 0.0

    def active_trx_source_info(self) -> Dict[str, Any]:
        return TRX_SIGNAL_SOURCES.get(self.trx_signal_source, TRX_SIGNAL_SOURCES["mistake"])

    def active_trx_topic_id(self) -> int:
        return int(self.active_trx_source_info()["topic_id"])

    def reset_trx_cycle(self, require_initial_win: bool = True) -> None:
        self.current_level = 1
        self.rev_level = 1
        self.trx_armed_by_win = not require_initial_win
        self.trx_has_active_signal = False
        self.trx_last_signal_num = None
        self.trx_open_bet = None
        self.trx_open_step = None
        self.trx_last_handled_key = ""

    def active_balance(self) -> float:
        return self.real_balance if self.mode == "REAL" else self.virtual_balance

    def split_working_balance(self) -> float:
        return max(0.0, self.active_balance())

    def is_target_reached(self) -> bool:
        if self.target_balance is None:
            return False
        return self.active_balance() >= self.target_balance

    def can_place_block_bet(self) -> bool:
        if not self.b0_gate_on:
            return True
        if self.mode != "REAL":
            return True
        return self.block_armed_by_loss

    def active_bet_level(self) -> int:
        return self.rev_level if self.bet_direction == "REVERSE" else self.current_level

    def set_active_bet_level(self, lvl: int) -> None:
        safe_lvl = max(1, int(lvl))
        if self.bet_direction == "REVERSE":
            self.rev_level = safe_lvl
        else:
            self.current_level = safe_lvl

    def resolve_bet_side(self, signal_side: str) -> str:
        s = str(signal_side).strip().upper()
        if s not in ("B", "S"):
            s = "B"
        if self.bet_direction == "REVERSE":
            return "S" if s == "B" else "B"
        return s

    def step_amount_for_level(self, lvl: int) -> int:
        b_idx = max(0, min(len(self.block_steps) - 1, self.block_index))
        steps = self.block_steps[b_idx]
        rel_idx = max(0, lvl - self.level_min)
        base_idx = min(len(steps) - 1, rel_idx)
        extra_mult = 1
        if rel_idx >= len(steps):
            extra_mult = 2 ** (rel_idx - (len(steps) - 1))
        return int(steps[base_idx] * extra_mult)

    def predict_side(self, items: List[Dict[str, Any]]) -> Tuple[str, int, int, int, int]:
        if not isinstance(items, list) or not items:
            return "B", 55, 55, 55, 65

        def _issue_key(row: Dict[str, Any]) -> Tuple[int, int]:
            if not isinstance(row, dict):
                return (0, 0)
            for key in ("issue", "period", "issueNumber", "id"):
                val = row.get(key)
                if val is not None and str(val).strip() != "":
                    try:
                        return (1, int(str(val).strip()))
                    except ValueError:
                        continue
            return (0, 0)

        ordered_items = items
        if any(_issue_key(r)[0] == 1 for r in items if isinstance(r, dict)):
            ordered_items = sorted(
                [r for r in items if isinstance(r, dict)],
                key=lambda r: _issue_key(r)[1],
                reverse=True,
            )

        digits: List[int] = []
        for row in ordered_items:
            if not isinstance(row, dict):
                continue
            raw_num = row.get("number")
            bs = str(row.get("bs", "")).strip().upper()
            d_val: Optional[int] = None

            if raw_num is not None and str(raw_num).strip() != "":
                try:
                    d_val = abs(int(float(str(raw_num).strip()))) % 10
                except (ValueError, TypeError):
                    d_val = None

            if d_val is None and bs in ("B", "S", "BIG", "SMALL"):
                d_val = 7 if bs in ("B", "BIG") else 2

            if d_val is not None:
                digits.append(d_val)

        seq = list(reversed(digits[:80]))
        n = len(seq)
        if n < 10:
            return "B", 55, 55, 55, 65

        bs_seq = ["B" if d >= 5 else "S" for d in seq]
        last_d = seq[-1]
        last_bs = bs_seq[-1]
        opp_bs = "S" if last_bs == "B" else "B"

        streak_len = 1
        for i in range(n - 1, 0, -1):
            if bs_seq[i] == bs_seq[i - 1]:
                streak_len += 1
            else:
                break

        chop_win = bs_seq[-16:]
        flips = sum(1 for i in range(1, len(chop_win)) if chop_win[i] != chop_win[i - 1])
        flip_rate = flips / max(1, len(chop_win) - 1)

        a_b = 0.0
        a_s = 0.0
        start_a = max(2, n - 22)
        flip_w = 0.0
        rep_w = 0.0
        for i in range(start_a, n):
            w_step = 1.30 * (0.91 ** ((n - 1) - i))
            flip_p = "S" if bs_seq[i - 1] == "B" else "B"
            if bs_seq[i] == flip_p:
                flip_w += w_step
            if bs_seq[i] == bs_seq[i - 1]:
                rep_w += w_step

        regime_boost = 1.12 if flip_rate >= 0.62 else (1.08 if streak_len >= 3 else 1.0)
        if flip_w > rep_w + 0.9:
            add_a = min(1.50, (0.55 + (flip_w - rep_w) * 0.16) * regime_boost)
            if opp_bs == "B":
                a_b += add_a
            else:
                a_s += add_a
        elif rep_w > flip_w + 0.9:
            add_a = min(1.35, (0.50 + (rep_w - flip_w) * 0.16) * (1.08 if flip_rate <= 0.38 else 0.92))
            if last_bs == "B":
                a_b += add_a
            else:
                a_s += add_a

        if streak_len >= 3:
            rev_a = min(1.00, 0.35 + (streak_len - 3) * 0.20)
            if opp_bs == "B":
                a_b += rev_a
            else:
                a_s += rev_a

        b_b = 0.0
        b_s = 0.0
        w1_b = 0.0
        w1_s = 0.0
        cnt1 = 0
        for i in range(n - 1):
            if seq[i] == last_d:
                cnt1 += 1
                w_rec = 1.35 * (0.93 ** ((n - 2) - i))
                if seq[i + 1] >= 5:
                    w1_b += w_rec
                else:
                    w1_s += w_rec

        if cnt1 >= 4 and (w1_b + w1_s) > 0:
            p1 = w1_b / (w1_b + w1_s)
            if p1 >= 0.62:
                b_b += min(1.25, (p1 - 0.5) * 2.8)
            elif p1 <= 0.38:
                b_s += min(1.25, (0.5 - p1) * 2.8)

        cnt2 = 0
        if n >= 3:
            prev_d = seq[-2]
            w2_b = 0.0
            w2_s = 0.0
            for i in range(n - 2):
                if seq[i] == prev_d and seq[i + 1] == last_d:
                    cnt2 += 1
                    w_rec2 = 1.35 * (0.92 ** ((n - 3) - i))
                    if seq[i + 2] >= 5:
                        w2_b += w_rec2
                    else:
                        w2_s += w_rec2
            if cnt2 >= 3 and (w2_b + w2_s) > 0:
                p2 = w2_b / (w2_b + w2_s)
                if p2 >= 0.64:
                    b_b += 0.95
                elif p2 <= 0.36:
                    b_s += 0.95

        c_b = 0.0
        c_s = 0.0
        w14 = seq[-14:]
        b14_ratio = sum(1 for d in w14 if d >= 5) / max(1, len(w14))
        if b14_ratio >= 0.64:
            c_s += 0.90
        elif b14_ratio <= 0.36:
            c_b += 0.90

        w28 = seq[-28:]
        b28_ratio = sum(1 for d in w28 if d >= 5) / max(1, len(w28))
        if b28_ratio >= 0.62:
            c_s += 0.35
        elif b28_ratio <= 0.38:
            c_b += 0.35

        wf_start = max(6, n - 14)
        hits = [0.0, 0.0, 0.0]
        valid_cnts = [0.0, 0.0, 0.0]

        for idx in range(wf_start, n):
            act = bs_seq[idx]

            sub = bs_seq[:idx]
            if len(sub) >= 2:
                ga = ("S" if sub[-1] == "B" else "B") if sub[-1] != sub[-2] else sub[-1]
                valid_cnts[0] += 1.0
                if ga == act:
                    hits[0] += 1.0

            d_cur = seq[idx - 1]
            tb = sum(1 for k in range(idx - 1) if seq[k] == d_cur and seq[k + 1] >= 5)
            ts = sum(1 for k in range(idx - 1) if seq[k] == d_cur and seq[k + 1] < 5)
            if tb + ts >= 3:
                gb = "B" if tb > ts else ("S" if ts > tb else ("B" if b28_ratio < 0.50 else "S"))
                valid_cnts[1] += 1.0
                if gb == act:
                    hits[1] += 1.0

            win_c = seq[max(0, idx - 14) : idx]
            if win_c:
                br_c = sum(1 for x in win_c if x >= 5) / len(win_c)
                gc = "S" if br_c >= 0.60 else ("B" if br_c <= 0.40 else ("B" if br_c < 0.50 else "S"))
                valid_cnts[2] += 1.0
                if gc == act:
                    hits[2] += 1.0

        acc_a = (hits[0] / valid_cnts[0]) if valid_cnts[0] > 0 else 0.50
        acc_b = (hits[1] / valid_cnts[1]) if valid_cnts[1] > 0 else 0.50
        acc_c = (hits[2] / valid_cnts[2]) if valid_cnts[2] > 0 else 0.50

        m_a = 0.80 + 0.50 * acc_a
        m_b = 0.80 + 0.50 * acc_b
        m_c = 0.80 + 0.50 * acc_c

        a_b, a_s = a_b * m_a, a_s * m_a
        b_b, b_s = b_b * m_b, b_s * m_b
        c_b, c_s = c_b * m_c, c_s * m_c

        groups = [(a_b, a_s), (b_b, b_s), (c_b, c_s)]
        votes: List[str] = []
        log_odds = 0.0
        for gb, gs in groups:
            if gb > gs + 0.12:
                votes.append("B")
            elif gs > gb + 0.12:
                votes.append("S")
            diff = max(-2.0, min(2.0, gb - gs))
            p_g = max(0.18, min(0.82, 1.0 / (1.0 + math.exp(-1.10 * diff))))
            log_odds += math.log(p_g / (1.0 - p_g))

        pre_b = a_b + b_b + c_b
        pre_s = a_s + b_s + c_s
        if abs(log_odds) < 0.12:
            cand_side = "B" if b28_ratio < 0.50 else "S"
        else:
            cand_side = "B" if log_odds > 0 else "S"

        agree_cnt = sum(1 for v in votes if v == cand_side)
        agreement = agree_cnt / 3.0

        if agree_cnt == 3:
            mult = 1.65
            opp_mult = 0.65
        elif agree_cnt == 2:
            mult = 1.30
            opp_mult = 0.72
        elif agree_cnt == 1:
            mult = 0.90
            opp_mult = 0.85
        else:
            mult = 0.70
            opp_mult = 0.85

        b_total = pre_b * (mult if cand_side == "B" else opp_mult)
        s_total = pre_s * (mult if cand_side == "S" else opp_mult)
        side = cand_side if abs(b_total - s_total) < 0.18 else ("B" if b_total > s_total else "S")

        tot_score = max(0.1, b_total + s_total)
        margin = abs(b_total - s_total) / tot_score
        prob_side = 1.0 / (1.0 + math.exp(-abs(log_odds)))

        wr = int(max(55, min(88, round(55 + margin * 15 + agreement * 12 + (prob_side - 0.5) * 12))))
        p_b28 = int(round(b28_ratio * 100))
        ctwf = int(max(55, min(90, p_b28 if side == "B" else 100 - p_b28)))
        ctwd = int(max(55, min(90, round(55 + agreement * 20 + abs(b14_ratio - 0.5) * 20))))
        esn = int(max(60, min(92, round(57 + margin * 16 + agreement * 13 + (prob_side - 0.5) * 12))))
        return side, wr, ctwf, ctwd, esn


state = BotState()
_signal_bot: Optional[Bot] = None


def _get_signal_bot(app: Application) -> Bot:
    global _signal_bot
    if WINGO_SIGNAL_BOT_TOKEN and WINGO_SIGNAL_BOT_TOKEN != AUTO_BET_BOT_TOKEN:
        if _signal_bot is None:
            _signal_bot = Bot(token=WINGO_SIGNAL_BOT_TOKEN)
        return _signal_bot
    return app.bot


def _close_submenus() -> None:
    state.mode_menu_open = False
    state.range_menu_open = False


def _reply_keyboard() -> ReplyKeyboardMarkup:
    if state.mode_menu_open:
        return ReplyKeyboardMarkup(
            [
                ["REAL", "VIRTUAL"],
                ["Back"],
            ],
            resize_keyboard=True,
        )

    if state.range_menu_open:
        return ReplyKeyboardMarkup(
            [
                ["1-3", "2-4", "3-5"],
                ["4-6", "5-7", "Back"],
            ],
            resize_keyboard=True,
        )

    trx_btn = "TRX [Active]" if state.active_game == "TRX" else "TRX"
    wingo_btn = "WINGO [Active]" if state.active_game == "WINGO" else "WINGO"
    src_btn = f"SigSrc: {state.active_trx_source_info()['short']}"
    dir_btn = f"Sig: {state.bet_direction}"
    flip_btn = "Flip2B: ON" if state.auto_flip_2blocks else "Flip2B: OFF"
    b0_btn = "B0: ON" if state.b0_gate_on else "B0: OFF"
    tgt_btn = "Target: OFF" if state.target_balance is None else f"Target: {state.target_balance:,.0f}"
    split_btn = "Split: ON" if state.split_active else "Split: OFF"
    return ReplyKeyboardMarkup(
        [
            [trx_btn, wingo_btn, src_btn, "Info"],
            ["Start", "Stop", "Mode"],
            ["Range", dir_btn, flip_btn, b0_btn, tgt_btn],
            ["Login", "Balance", "Rebalance", split_btn, "Reset"],
        ],
        resize_keyboard=True,
    )


async def _send_bet_log(app: Application, text: str) -> None:
    targets = set(state.chat_ids)
    if ADMIN_USER_ID is not None:
        targets.add(ADMIN_USER_ID)
    if DEFAULT_CHAT_ID is not None:
        targets.add(DEFAULT_CHAT_ID)
    for cid in targets:
        try:
            await app.bot.send_message(chat_id=cid, text=text)
        except Exception as exc:
            print(f"[BET_MSG_ERR] chat_id={cid} err={exc}", flush=True)


async def _send_signal_channel(app: Application, text: str) -> None:
    if not state.signal_on:
        return
    if WINGO_SIGNAL_CHANNEL_ID is None:
        print("[SIGNAL_ERR] WINGO_SIGNAL_CHANNEL_ID / SIGNAL_CHANNEL_ID is not set.", flush=True)
        return
    sig_bot = _get_signal_bot(app)
    try:
        await sig_bot.send_message(chat_id=WINGO_SIGNAL_CHANNEL_ID, text=text)
    except Exception as exc:
        print(f"[SIGNAL_ERR] channel_id={WINGO_SIGNAL_CHANNEL_ID} err={exc}", flush=True)


async def _fetch_real_balance_cached(force: bool = False) -> Tuple[bool, float, str]:
    now = time.time()
    if (
        not force
        and state.cached_real_balance is not None
        and (now - state.cached_real_balance_at) < BALANCE_CACHE_TTL
    ):
        return True, state.cached_real_balance, ""

    if now < state.rate_limit_until:
        rem = int(max(1, state.rate_limit_until - now))
        if state.cached_real_balance is not None:
            return True, state.cached_real_balance, f"Cached ({rem}s cooldown)"
        return False, 0.0, f"Requests are too frequent (wait {rem}s)"

    ok, bal, err = await state.client.get_balance()
    if ok:
        state.real_balance = bal
        state.cached_real_balance = bal
        state.cached_real_balance_at = time.time()
        return True, bal, ""

    if "frequent" in err.lower() or "429" in err.lower() or "429" in str(state.client.last_error):
        state.rate_limit_until = time.time() + 25.0
        if state.cached_real_balance is not None:
            return True, state.cached_real_balance, "Cached (rate limited)"
        return False, 0.0, "Requests are too frequent, Please try again later"

    return False, 0.0, err


async def _check_and_stop_if_target_reached(app: Application, game_tag: str = "") -> bool:
    if not state.auto_bet_on or state.target_balance is None:
        return False
    bal = state.active_balance()
    if bal >= state.target_balance:
        state.auto_bet_on = False
        prefix = f"[{game_tag}] " if game_tag else ""
        await _send_bet_log(
            app,
            f"{E_TARGET} {prefix}Target balance reached! Bal: {bal:,.2f} >= Target: {state.target_balance:,.2f}. Auto-Bet STOPPED.",
        )
        return True
    return False


def _apply_rebalance_for_balance(bal: float) -> str:
    state.block_steps = _compute_block_steps_from_balance(bal)
    state.last_rebalance_balance = bal
    b1, b2, b3, b4 = state.block_steps
    res_line = f"Reserved (50%): {state.reserved_balance:,.2f}\n" if state.split_active and state.reserved_balance > 0 else ""
    return (
        f"Bal: {bal:,.2f} (10% Next: {bal * 1.10:,.2f})\n"
        f"{res_line}"
        f"B1: {b1[0]:,} / {b1[1]:,} / {b1[2]:,}\n"
        f"B2: {b2[0]:,} / {b2[1]:,} / {b2[2]:,}\n"
        f"B3: {b3[0]:,} / {b3[1]:,} / {b3[2]:,}\n"
        f"B4: {b4[0]:,} / {b4[1]:,} / {b4[2]:,}"
    )


async def _toggle_split_50_50(enable: Optional[bool] = None) -> Tuple[bool, str]:
    target_on = (not state.split_active) if enable is None else bool(enable)

    if state.mode == "REAL":
        ok, bal, note = await _fetch_real_balance_cached(force=True)
        if not ok:
            return False, f"REAL balance fetch failed: {note}"
    else:
        bal = state.virtual_balance

    if target_on:
        if bal <= 0:
            return False, "Balance is 0, cannot turn Split ON."
        half = round(bal / 2.0, 2)
        reserve_part = round(bal - half, 2)
        if state.mode == "VIRTUAL":
            state.virtual_balance = half
        else:
            state.real_balance = half
            if state.cached_real_balance is not None:
                state.cached_real_balance = half
        state.reserved_balance = round(state.reserved_balance + reserve_part, 2)
        state.split_active = True
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
        details = _apply_rebalance_for_balance(half)
        return True, (
            f"Split 50/50 -> ON ({state.mode})\n"
            f"Active Pool: {half:,.2f} | Reserved: {state.reserved_balance:,.2f}\n{details}"
        )
    else:
        merged = round(bal + state.reserved_balance, 2)
        state.reserved_balance = 0.0
        state.split_active = False
        if state.mode == "VIRTUAL":
            state.virtual_balance = merged
        else:
            state.real_balance = merged
            if state.cached_real_balance is not None:
                state.cached_real_balance = merged
        details = _apply_rebalance_for_balance(merged)
        return True, (
            f"Split 50/50 -> OFF ({state.mode})\n"
            f"Combined Balance: {merged:,.2f}\n{details}"
        )


async def _perform_rebalance(reset_block: bool = True) -> Tuple[bool, str]:
    if state.mode == "REAL":
        ok, bal, note = await _fetch_real_balance_cached(force=True)
        if not ok:
            return False, f"REAL balance fetch failed: {note}"
    else:
        bal = state.virtual_balance

    if reset_block:
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.resume_b1_after_5_wins = False
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
        if state.mode == "REAL":
            state.block_armed_by_loss = not state.b0_gate_on

    details = _apply_rebalance_for_balance(bal)
    return True, f"Rebalanced ({state.mode}) -> B{state.block_index + 1} / L{state.active_bet_level()}\n{details}"


async def _check_auto_rebalance_10pct(app: Application) -> None:
    if state.waiting_for_5_wins:
        return
    bal = state.split_working_balance()
    if state.last_rebalance_balance <= 0:
        state.last_rebalance_balance = bal
        return
    if bal >= state.last_rebalance_balance * 1.10:
        old_bal = state.last_rebalance_balance
        details = _apply_rebalance_for_balance(bal)
        state.block_index = 0
        state.block_wins_count = 0
        await _send_bet_log(
            app,
            f"{E_CHART} Auto-Rebalance (+10% reached: {old_bal:,.2f} -> {bal:,.2f}) -> B1\n{details}",
        )


def _format_info_text() -> str:
    mode_str = f"{state.mode} ({'RUN' if state.auto_bet_on else 'STOP'})"
    sig_str = f"ON ({WINGO_POLL_INTERVAL:g}s)" if state.signal_on else "OFF"
    trx_listener_str = "Connected" if state.telethon_connected else "Offline"
    src_info = state.active_trx_source_info()
    if state.active_game == "TRX":
        arm_str = "Armed" if state.trx_armed_by_win else "Wait-1st-WIN"
        game_label = f"TRX Direct Bet ({src_info['short']} #{src_info['topic_id']} | {trx_listener_str} | {arm_str})"
    else:
        game_label = f"WINGO 30S (TRX Src: {src_info['short']} #{src_info['topic_id']})"
    bal_val = state.active_balance()
    tgt_str = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
    dir_label = "FOLLOW (အတည့်)" if state.bet_direction == "FOLLOW" else "REVERSE (ပြောင်းပြန်)"
    flip_cfg = "ON" if state.auto_flip_2blocks else "OFF"
    b0_cfg = "ON" if state.b0_gate_on else "OFF"
    active_lvl = state.active_bet_level()

    b1, b2, b3, b4 = state.block_steps
    b1_mark = f" {E_WIN} (Active)" if state.block_index == 0 else ""
    b2_mark = f" {E_WIN} (Active)" if state.block_index == 1 else ""
    b3_mark = f" {E_WIN} (Active)" if state.block_index == 2 else ""
    b4_mark = f" {E_WIN} (Active)" if state.block_index == 3 else ""

    tot_games = state.wins + state.losses
    wr = int(round((state.wins / tot_games) * 100)) if tot_games > 0 else 62

    if state.waiting_for_5_wins:
        status_line = f"{E_WAIT} Wait {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins: {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} -> Next B{state.pending_block_target_after_5_wins + 1}\n"
    elif state.mode == "REAL" and state.b0_gate_on and not state.block_armed_by_loss:
        status_line = f"{E_WAIT} B0 (Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1)\n"
    elif state.block_index == 0 and state.mode == "REAL" and state.b0_gate_on and state.block_armed_by_loss:
        status_line = f"{E_PIN} B1 Wins to B0: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"
    elif state.block_index > 0:
        status_line = f"{E_PIN} B{state.block_index + 1} Wins to B1: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"
    else:
        status_line = ""

    if state.auto_flip_2blocks:
        flip_note = " (Flip after 5 wins)" if state.flip_direction_on_next_block else ""
        lost_blk_line = (
            f"{E_WARN} Auto-Flip (2B): {flip_cfg} | B0 Gate: {b0_cfg} | "
            f"Lost Blocks: {state.consecutive_lost_blocks}/{BLOCKS_TO_FLIP_DIRECTION}{flip_note}\n"
        )
    else:
        lost_blk_line = f"{E_WARN} Auto-Flip (2B): {flip_cfg} | B0 Gate: {b0_cfg}\n"

    split_line = (
        f"{E_CASH} Split 50/50: {'ON' if state.split_active else 'OFF'} | Reserve: {state.reserved_balance:,.2f}\n"
        if (state.split_active or state.reserved_balance > 0)
        else ""
    )

    return (
        f"{E_INFO} INFO (CTW + 5D-ESN | 4 Blocks x105)\n"
        f"{E_GAME} Game: {game_label} | {E_ROBOT} {mode_str} | {E_SIGNAL} Sig: {sig_str}\n"
        f"{E_CHART} WR: {wr}% | {E_PIN} BetL{active_lvl} (SigL{state.current_level}) | Range: {state.range_label} | B{state.block_index + 1}\n"
        f"{E_TARGET} Bet Mode: {dir_label}\n"
        f"{lost_blk_line}"
        f"{status_line}"
        f"{split_line}"
        f"{E_MONEY} Bal: {bal_val:,.2f} | {E_CASH} P/L: {state.net_pnl:+.2f} | {E_TARGET} TgtBal: {tgt_str}\n\n"
        f"{E_BRICK} B1: {b1[0]:,} / {b1[1]:,} / {b1[2]:,}{b1_mark}\n"
        f"{E_BRICK} B2: {b2[0]:,} / {b2[1]:,} / {b2[2]:,}{b2_mark}\n"
        f"{E_BRICK} B3: {b3[0]:,} / {b3[1]:,} / {b3[2]:,}{b3_mark}\n"
        f"{E_BRICK} B4: {b4[0]:,} / {b4[1]:,} / {b4[2]:,}{b4_mark}"
    )


def _issue_matches(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    return len(a) >= 3 and len(b) >= 3 and a[-3:] == b[-3:]


def _pick_latest_item(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    def _key(x: Dict[str, Any]) -> Tuple[int, str]:
        iss = str(x.get("issue", ""))
        return (int(iss) if iss.isdigit() else -1, iss)

    return max(items, key=_key)


def _maybe_flip_direction_on_next_block() -> str:
    if not state.auto_flip_2blocks:
        state.flip_direction_on_next_block = False
        return ""
    if not state.flip_direction_on_next_block:
        return ""
    old_dir = state.bet_direction
    new_dir = "REVERSE" if old_dir == "FOLLOW" else "FOLLOW"
    state.bet_direction = new_dir
    state.flip_direction_on_next_block = False
    state.consecutive_lost_blocks = 0
    return f" | Direction flipped: {old_dir} -> {new_dir}"


async def _apply_win_progression(app: Application, game_tag: str) -> None:
    if state.waiting_for_5_wins:
        state.signal_win_streak += 1
        if state.signal_win_streak >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
            target_b = min(MAX_BLOCK_INDEX, state.pending_block_target_after_5_wins)
            state.block_index = target_b
            state.waiting_for_5_wins = False
            state.signal_win_streak = 0
            state.block_wins_count = 0
            if state.resume_b1_after_5_wins and target_b == 0:
                state.block_armed_by_loss = True
                state.resume_b1_after_5_wins = False
            flip_msg = _maybe_flip_direction_on_next_block()
            await _send_bet_log(
                app,
                f"{E_WIN} [{game_tag}] {REQUIRED_WINS_TO_ADVANCE_OR_RESET} {state.bet_direction} Wins reached! Advancing to B{state.block_index + 1} (Range {state.range_label}){flip_msg}.",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WAIT} [{game_tag}] {state.bet_direction} Win {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} (Waiting for B{state.pending_block_target_after_5_wins + 1}).",
            )


async def _apply_loss_progression(app: Application, game_tag: str, prev_lvl: int) -> None:
    if prev_lvl < state.level_max:
        return

    # In REAL mode with B0 gate ON, losing up to level_max in B0 waits for 5 wins before arming B1 real bets
    if state.mode == "REAL" and state.b0_gate_on and not state.block_armed_by_loss:
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.waiting_for_5_wins = True
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.pending_block_target_after_5_wins = 0
        state.resume_b1_after_5_wins = True
        await _send_bet_log(
            app,
            f"{E_WAIT} [{game_tag}] B0 loss up to L{state.level_max} completed! "
            f"Waiting for {REQUIRED_WINS_TO_ADVANCE_OR_RESET} {state.bet_direction} wins before starting B1 (L1).",
        )
        return

    flip_note = ""
    if state.auto_flip_2blocks:
        state.consecutive_lost_blocks += 1
        if state.consecutive_lost_blocks >= BLOCKS_TO_FLIP_DIRECTION:
            state.flip_direction_on_next_block = True
            next_dir = "REVERSE" if state.bet_direction == "FOLLOW" else "FOLLOW"
            flip_note = f" [{BLOCKS_TO_FLIP_DIRECTION} blocks lost -> will switch {state.bet_direction} to {next_dir} after {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins]"

    if state.block_index >= MAX_BLOCK_INDEX:
        bal = state.active_balance()
        if state.split_active and state.reserved_balance > 0:
            bal = round(bal + state.reserved_balance, 2)
            state.reserved_balance = 0.0
            state.split_active = False
            if state.mode == "VIRTUAL":
                state.virtual_balance = bal
            else:
                state.real_balance = bal
                if state.cached_real_balance is not None:
                    state.cached_real_balance = bal

        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.waiting_for_5_wins = state.b0_gate_on
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.pending_block_target_after_5_wins = 0
        state.resume_b1_after_5_wins = state.b0_gate_on
        state.block_armed_by_loss = not state.b0_gate_on
        details = _apply_rebalance_for_balance(bal)
        wait_txt = (
            f"waiting {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to resume B1"
            if state.b0_gate_on
            else "B0 gate OFF -> ready on B1"
        )
        await _send_bet_log(
            app,
            f"{E_WARN} [{game_tag}] B{MAX_BLOCK_INDEX + 1} max (L{state.level_max}) lost!{flip_note} Rebalanced with full available pool & {wait_txt}:\n{details}",
        )
        return

    if not state.waiting_for_5_wins:
        state.waiting_for_5_wins = True
        state.signal_win_streak = 0
        state.pending_block_target_after_5_wins = min(MAX_BLOCK_INDEX, state.block_index + 1)
        await _send_bet_log(
            app,
            f"{E_WARN} [{game_tag}] Range {state.range_label} max (L{state.level_max}) lost on B{state.block_index + 1} ({state.bet_direction}).{flip_note} "
            f"Pausing bet & waiting for {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins -> B{state.pending_block_target_after_5_wins + 1}.",
        )


def _record_block_win_and_check_b0(mode: str) -> str:
    """
    Counts wins within the active block/range:
    - On B1 (block_index == 0) in REAL mode (when armed and B0 gate is ON): 5 wins returns to B0 (unarmed).
    - On B2..B4 (block_index > 0): 5 wins returns to B1 (and B0 in REAL mode if B0 gate is ON).
    """
    if state.block_index == 0 and mode == "REAL" and state.b0_gate_on and state.block_armed_by_loss:
        state.block_wins_count += 1
        if state.block_wins_count >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
            state.block_wins_count = 0
            state.block_armed_by_loss = False
            state.consecutive_lost_blocks = 0
            state.flip_direction_on_next_block = False
            state.current_level = 1
            state.rev_level = 1
            return (
                f"\n{E_WIN} {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins on B1 completed -> "
                f"Returned to B0 (Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1)!"
            )
        return f"\n{E_PIN} B1 Win progress to B0: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}"

    if state.block_index > 0:
        state.block_wins_count += 1
        if state.block_wins_count >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
            prev_b = state.block_index + 1
            state.block_index = 0
            state.block_wins_count = 0
            state.consecutive_lost_blocks = 0
            state.flip_direction_on_next_block = False
            if mode == "REAL" and state.b0_gate_on:
                state.block_armed_by_loss = False
                return (
                    f"\n{E_WIN} {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins on B{prev_b} completed -> "
                    f"Returned to B0 (Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1)!"
                )
            return f"\n{E_WIN} {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins on B{prev_b} completed -> Returned to B1!"
        return f"\n{E_PIN} B{state.block_index + 1} Win progress: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}"

    return ""


async def _settle_pending_if_resolved(app: Application, latest_issue: str, latest_bs: str) -> None:
    short_issue = latest_issue[-3:]

    sig_pending = state.pending_signal
    sig_won: Optional[bool] = None
    if sig_pending:
        p_issue = str(sig_pending.get("issue", ""))
        if _issue_matches(p_issue, latest_issue):
            state.pending_signal = None
            sig_side = str(sig_pending.get("side", "B")).upper()
            sig_lvl = int(sig_pending.get("level", 1))
            rev_side = "S" if sig_side == "B" else "B"
            prev_rev_lvl = state.rev_level
            tag = f"{sig_side}{sig_lvl}"
            sig_won = (sig_side == latest_bs)
            rev_won = (rev_side == latest_bs)

            if rev_won:
                state.rev_level = 1
            else:
                state.rev_level = max(1, prev_rev_lvl + 1)

            if sig_won:
                await _send_signal_channel(app, f"{E_WIN} WIN \u2014 {short_issue} ({tag}) {E_CELEB}")
                state.current_level = 1
            else:
                state.current_level = max(1, sig_lvl + 1)

            dir_won = rev_won if state.bet_direction == "REVERSE" else sig_won
            dir_prev_lvl = prev_rev_lvl if state.bet_direction == "REVERSE" else sig_lvl

            if dir_won:
                await _apply_win_progression(app, "WINGO 30S")
            else:
                await _apply_loss_progression(app, "WINGO 30S", dir_prev_lvl)

    pending = state.pending_bet
    if pending:
        p_bet_issue = str(pending.get("issue", ""))
        if _issue_matches(p_bet_issue, latest_issue):
            state.pending_bet = None
            side = str(pending["side"]).upper()
            amt = float(pending["amount"])
            mode = pending["mode"]
            bet_dir = str(pending.get("direction", "FOLLOW")).upper()
            won = (side == latest_bs)

            if won:
                payout = round(amt * 0.96, 2)
                state.net_pnl = round(state.net_pnl + payout, 2)
                state.wins += 1
                if mode == "VIRTUAL":
                    state.virtual_balance = round(state.virtual_balance + amt + payout, 2)
                else:
                    state.real_balance = round(state.real_balance + amt + payout, 2)
                    if state.cached_real_balance is not None:
                        state.cached_real_balance = state.real_balance

                extra_note = _record_block_win_and_check_b0(mode)

                await _send_bet_log(
                    app,
                    f"{E_WIN} WIN [WINGO 30S | {mode} | {bet_dir}] \u2022 {short_issue} (Result: {latest_bs}) | +{payout:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}{extra_note}",
                )
            else:
                state.net_pnl = round(state.net_pnl - amt, 2)
                state.losses += 1
                await _send_bet_log(
                    app,
                    f"{E_LOSS} LOSS [WINGO 30S | {mode} | {bet_dir}] \u2022 {short_issue} (Result: {latest_bs}) | -{amt:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
                )

    if sig_won is not None:
        await _check_auto_rebalance_10pct(app)
    await _check_and_stop_if_target_reached(app, "WINGO 30S")


async def _process_new_issue(app: Application, items: List[Dict[str, Any]]) -> None:
    if not items:
        return
    latest = _pick_latest_item(items)
    latest_issue = str(latest.get("issue", ""))
    latest_bs = str(latest.get("bs", "")).upper()

    if not latest_issue or latest_bs not in ("B", "S"):
        return
    if latest_issue == state.last_seen_issue:
        return
    state.last_seen_issue = latest_issue

    await _settle_pending_if_resolved(app, latest_issue, latest_bs)

    side, _, _, _, _ = state.predict_side(items)
    bet_side = state.resolve_bet_side(side)
    side_word = "BIG" if bet_side == "B" else "SMALL"
    next_issue = str(int(latest_issue) + 1) if latest_issue.isdigit() else latest_issue
    short_next = next_issue[-3:]

    sig_lvl = state.current_level
    bet_lvl = state.active_bet_level()
    blk = state.block_index + 1

    if next_issue != state.last_sent_signal_issue:
        state.last_sent_signal_issue = next_issue
        state.pending_signal = {
            "issue": next_issue,
            "side": side,
            "level": sig_lvl,
        }
        if state.signal_on:
            await _send_signal_channel(app, f"{short_next} \u2014 {side}{sig_lvl}")

    if await _check_and_stop_if_target_reached(app, "WINGO 30S"):
        return

    if not state.auto_bet_on:
        print(f"[WINGO_SKIP_BET] next={short_next} auto_bet_on=False", flush=True)
        return

    if not state.can_place_block_bet():
        print(f"[WINGO_SKIP_B0] next={short_next} waiting loss/5-wins to B1", flush=True)
        return

    if state.waiting_for_5_wins:
        print(f"[WINGO_SKIP_BET] next={short_next} waiting_for_5_wins=True", flush=True)
        return

    if bet_lvl < state.level_min or bet_lvl > state.level_max:
        print(f"[WINGO_SKIP_BET] next={short_next} bet_lvl=L{bet_lvl} range={state.range_label}", flush=True)
        await _send_bet_log(
            app,
            f"{E_WAIT} [WINGO 30S | {state.mode} | {state.bet_direction}] \u2022 {short_next} \u2014 L{bet_lvl} (Sig:{side}{sig_lvl} -> Bet:{bet_side}{bet_lvl}) | Outside Range {state.range_label}",
        )
        return

    amt = state.step_amount_for_level(bet_lvl)
    if state.mode == "VIRTUAL" and state.virtual_balance < amt:
        state.auto_bet_on = False
        await _send_bet_log(app, f"{E_WARN} VIRTUAL balance insufficient. Auto-Bet stopped.")
        return

    if BET_DELAY_SEC > 0:
        await asyncio.sleep(BET_DELAY_SEC)

    if state.mode == "REAL":
        print(f"[WINGO_TRY_BET] next={short_next} side={bet_side} lvl=L{bet_lvl} amt={amt}", flush=True)
        try:
            ok_bet, bet_msg = await asyncio.wait_for(
                state.client.place_bet(
                    type_id=WINGO_TYPE_ID,
                    issue_number=next_issue,
                    side=bet_side,
                    amount=amt,
                    mode="REAL",
                ),
                timeout=8.0,
            )
        except asyncio.TimeoutError:
            ok_bet, bet_msg = False, "place_bet timeout (8s)"
        except Exception as exc:
            ok_bet, bet_msg = False, f"{type(exc).__name__}: {exc}"

        print(f"[WINGO_BET_REAL] next={short_next} side={bet_side} amt={amt} ok={ok_bet} msg={bet_msg!r}", flush=True)
        if ok_bet:
            state.real_balance = round(max(0.0, state.real_balance - amt), 2)
            if state.cached_real_balance is not None:
                state.cached_real_balance = state.real_balance
            state.pending_bet = {
                "issue": next_issue,
                "side": bet_side,
                "signal_side": side,
                "direction": state.bet_direction,
                "amount": amt,
                "mode": "REAL",
                "level": bet_lvl,
            }
            await _send_bet_log(
                app,
                f"{E_TARGET} BET [WINGO 30S | REAL | {state.bet_direction}] \u2022 {short_next} \u2014 {side_word} (Sig:{side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
                f"{E_MONEY} Amount: {amt:,} | Block {blk}",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WARN} BET FAILED [WINGO 30S | REAL | {state.bet_direction}] \u2022 {short_next} (L{bet_lvl}) | Error: {bet_msg}",
            )
    else:
        state.virtual_balance = round(state.virtual_balance - amt, 2)
        state.pending_bet = {
            "issue": next_issue,
            "side": bet_side,
            "signal_side": side,
            "direction": state.bet_direction,
            "amount": amt,
            "mode": "VIRTUAL",
            "level": bet_lvl,
        }
        print(f"[WINGO_BET_VIRT] next={short_next} side={bet_side} amt={amt}", flush=True)
        await _send_bet_log(
            app,
            f"{E_TARGET} BET [WINGO 30S | VIRTUAL | {state.bet_direction}] \u2022 {short_next} \u2014 {side_word} (Sig:{side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
            f"{E_MONEY} Amount: {amt:,} | Block {blk}",
        )


# --- TRX Direct Bet + WIN-First Cycle + Active-Signal WIN/LOSS + Sequential 1,2,3... Level & 5-Win Block Rules (typeId=13) ---

async def _handle_trx_channel_win(app: Application) -> None:
    open_bet = state.trx_open_bet
    open_step = state.trx_open_step
    state.trx_open_bet = None
    state.trx_open_step = None

    if open_bet:
        amt = float(open_bet["amount"])
        mode = str(open_bet["mode"])
        bet_dir = str(open_bet["direction"])
        suffix = str(open_bet["suffix"])
        win_lvl = int(open_bet["level"])

        payout = round(amt * 0.96, 2)
        state.net_pnl = round(state.net_pnl + payout, 2)
        state.wins += 1
        state.current_level = 1
        state.rev_level = 1

        if mode == "VIRTUAL":
            state.virtual_balance = round(state.virtual_balance + amt + payout, 2)
        else:
            state.real_balance = round(state.real_balance + amt + payout, 2)
            if state.cached_real_balance is not None:
                state.cached_real_balance = state.real_balance

        extra_note = _record_block_win_and_check_b0(mode)

        await _send_bet_log(
            app,
            f"{E_WIN} WIN [TRX | {mode} | {bet_dir}] \u2022 {suffix} (L{win_lvl} -> L1) | +{payout:.2f}\n"
            f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}{extra_note}",
        )
        await _apply_win_progression(app, "TRX")
        await _check_auto_rebalance_10pct(app)
        await _check_and_stop_if_target_reached(app, "TRX")
    elif open_step:
        win_lvl = int(open_step.get("level", state.active_bet_level()))
        suffix = str(open_step.get("suffix", "-"))
        state.current_level = 1
        state.rev_level = 1
        await _send_bet_log(
            app,
            f"{E_WIN} WIN [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} (L{win_lvl} -> L1)",
        )
        await _apply_win_progression(app, "TRX")
        await _check_and_stop_if_target_reached(app, "TRX")
    else:
        state.current_level = 1
        state.rev_level = 1
        if not state.trx_armed_by_win:
            state.trx_armed_by_win = True
            await _send_bet_log(
                app,
                f"{E_WIN} [TRX] First WIN received! Armed & counting signals from L1 (Range {state.range_label} | B{state.block_index + 1}).",
            )


async def _settle_previous_trx_step_as_loss_if_any(app: Application) -> None:
    open_bet = state.trx_open_bet
    open_step = state.trx_open_step
    state.trx_open_bet = None
    state.trx_open_step = None

    if open_bet:
        amt = float(open_bet["amount"])
        mode = str(open_bet["mode"])
        bet_dir = str(open_bet["direction"])
        suffix = str(open_bet["suffix"])
        prev_lvl = int(open_bet["level"])

        state.net_pnl = round(state.net_pnl - amt, 2)
        state.losses += 1
        next_lvl = max(1, prev_lvl + 1)
        state.current_level = next_lvl
        state.rev_level = next_lvl

        await _send_bet_log(
            app,
            f"{E_LOSS} LOSS [TRX | {mode} | {bet_dir}] \u2022 {suffix} (L{prev_lvl} -> L{next_lvl}) | -{amt:.2f}\n"
            f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
        )
        await _apply_loss_progression(app, "TRX", prev_lvl)
    elif open_step:
        prev_lvl = int(open_step.get("level", state.active_bet_level()))
        suffix = str(open_step.get("suffix", "-"))
        next_lvl = max(1, prev_lvl + 1)
        state.current_level = next_lvl
        state.rev_level = next_lvl
        await _send_bet_log(
            app,
            f"{E_LOSS} LOSS [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} (L{prev_lvl} -> L{next_lvl})",
        )
        await _apply_loss_progression(app, "TRX", prev_lvl)


async def _execute_trx_direct_bet(app: Application, suffix: str, raw_side: str) -> None:
    if state.active_game != "TRX":
        return

    sig_key = f"{suffix}:{raw_side}"
    if sig_key == state.trx_last_handled_key:
        return
    state.trx_last_handled_key = sig_key

    if not state.trx_armed_by_win:
        print(f"[TRX_WAIT_WIN] suffix={suffix} side={raw_side} skipped until first WIN message.", flush=True)
        return

    cur_num = int(suffix) if suffix.isdigit() else None
    if state.trx_last_signal_num is not None and cur_num is not None and cur_num > state.trx_last_signal_num + 1:
        skipped_cnt = cur_num - state.trx_last_signal_num - 1
        print(
            f"[TRX_SILENT_SKIP] Skipped {skipped_cnt} rounds ({state.trx_last_signal_num + 1}..{cur_num - 1}) silently.",
            flush=True,
        )
    if cur_num is not None:
        state.trx_last_signal_num = cur_num

    sig_lvl = state.current_level
    bet_lvl = state.active_bet_level()
    bet_side = state.resolve_bet_side(raw_side)
    side_word = "BIG" if bet_side == "B" else "SMALL"
    blk = state.block_index + 1

    print(
        f"[TRX_BET_NOW] suffix={suffix} raw_side={raw_side} -> bet={bet_side}{bet_lvl}({state.bet_direction}) blk=B{blk} mode={state.mode} auto={state.auto_bet_on}",
        flush=True,
    )

    if await _check_and_stop_if_target_reached(app, "TRX"):
        return

    if not state.auto_bet_on:
        return

    state.trx_open_step = {
        "suffix": suffix,
        "side": bet_side,
        "level": bet_lvl,
    }

    if not state.can_place_block_bet():
        print(f"[TRX_SKIP_B0] suffix={suffix} waiting loss/5-wins to B1", flush=True)
        return

    if state.waiting_for_5_wins:
        await _send_bet_log(
            app,
            f"{E_WAIT} [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} \u2014 L{bet_lvl} | Waiting {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins -> B{state.pending_block_target_after_5_wins + 1}",
        )
        return

    if bet_lvl < state.level_min or bet_lvl > state.level_max:
        await _send_bet_log(
            app,
            f"{E_WAIT} [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} \u2014 L{bet_lvl} (Sig:{raw_side}{sig_lvl} -> Bet:{bet_side}{bet_lvl}) | Outside Range {state.range_label}",
        )
        return

    amt = state.step_amount_for_level(bet_lvl)
    if state.mode == "VIRTUAL" and state.virtual_balance < amt:
        state.auto_bet_on = False
        await _send_bet_log(app, f"{E_WARN} [TRX] VIRTUAL balance insufficient. Auto-Bet stopped.")
        return

    if BET_DELAY_SEC > 0:
        await asyncio.sleep(BET_DELAY_SEC)

    if state.mode == "REAL":
        async with state.poll_lock:
            ok_bet, bet_msg = await state.client.place_bet(
                type_id=TRX_TYPE_ID,
                issue_number=suffix,
                side=bet_side,
                amount=amt,
                mode="REAL",
            )
        if ok_bet:
            state.real_balance = round(max(0.0, state.real_balance - amt), 2)
            if state.cached_real_balance is not None:
                state.cached_real_balance = state.real_balance
            state.trx_open_bet = {
                "suffix": suffix,
                "side": bet_side,
                "amount": amt,
                "mode": "REAL",
                "direction": state.bet_direction,
                "level": bet_lvl,
            }
            await _send_bet_log(
                app,
                f"{E_TARGET} BET [TRX | REAL | {state.bet_direction}] \u2022 {suffix} \u2014 {side_word} (Sig:{raw_side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
                f"{E_MONEY} Amount: {amt:,} | Block {blk}",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WARN} BET FAILED [TRX | REAL | {state.bet_direction}] \u2022 {suffix} (L{bet_lvl}) | Error: {bet_msg}",
            )
    else:
        state.virtual_balance = round(state.virtual_balance - amt, 2)
        state.trx_open_bet = {
            "suffix": suffix,
            "side": bet_side,
            "amount": amt,
            "mode": "VIRTUAL",
            "direction": state.bet_direction,
            "level": bet_lvl,
        }
        await _send_bet_log(
            app,
            f"{E_TARGET} BET [TRX | VIRTUAL | {state.bet_direction}] \u2022 {suffix} \u2014 {side_word} (Sig:{raw_side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
            f"{E_MONEY} Amount: {amt:,} | Block {blk}",
        )


async def _wingo_poll_loop(app: Application) -> None:
    print(f"[WINGO 30S] Poll loop ready (interval={WINGO_POLL_INTERVAL}s, bet_delay={BET_DELAY_SEC}s).", flush=True)
    while True:
        try:
            if state.active_game != "WINGO":
                await asyncio.sleep(0.5)
                continue

            now = time.time()
            if now < state.rate_limit_until:
                await asyncio.sleep(min(1.5, state.rate_limit_until - now))
                continue

            async with state.poll_lock:
                state.last_poll_at = time.time()
                ok, items, err = await state.client.get_history(
                    type_id=WINGO_TYPE_ID,
                    page_no=1,
                    page_size=80,
                )

            if ok and items:
                await _process_new_issue(app, items)
            elif "429" in err or "frequent" in err.lower():
                state.rate_limit_until = time.time() + 10.0

        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"[WINGO_POLL_ERR] {type(exc).__name__}: {exc}", flush=True)

        await asyncio.sleep(WINGO_POLL_INTERVAL)


async def _trx_signal_dispatcher_loop(app: Application) -> None:
    print("[TRX] Direct bet dispatcher ready (WIN-first arming + active-signal WIN/LOSS + 1,2,3... levels + 5-win block rules).", flush=True)
    while True:
        try:
            if state.active_game != "TRX":
                await asyncio.sleep(0.5)
                continue

            while not state.trx_win_queue.empty():
                _ = state.trx_win_queue.get_nowait()
                await _handle_trx_channel_win(app)

            while not state.trx_loss_queue.empty():
                _ = state.trx_loss_queue.get_nowait()
                await _settle_previous_trx_step_as_loss_if_any(app)

            while not state.trx_signal_queue.empty():
                inc = state.trx_signal_queue.get_nowait()
                created_at = float(inc.get("received_at", 0.0))
                if (time.time() - created_at) <= TRX_SIGNAL_MAX_AGE_SEC:
                    suffix = str(inc.get("issue_suffix", ""))
                    raw_side = str(inc.get("side", "B")).upper()
                    if suffix and raw_side in ("B", "S"):
                        await _execute_trx_direct_bet(app, suffix, raw_side)

        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"[TRX_DISPATCH_ERR] {type(exc).__name__}: {exc}", flush=True)

        await asyncio.sleep(0.05)


async def _telethon_listener_loop() -> None:
    if not TG_API_ID or not TG_API_HASH or not TG_SESSION_STRING:
        print("[TELETHON] Missing TG_API_ID / TG_API_HASH / TG_SESSION_STRING; listener disabled.", flush=True)
        return

    while True:
        tg_client: Optional[TelegramClient] = None
        try:
            tg_client = TelegramClient(StringSession(TG_SESSION_STRING), TG_API_ID, TG_API_HASH)
            await tg_client.connect()
            if not await tg_client.is_user_authorized():
                print("[TELETHON_ERR] Session string not authorized.", flush=True)
                state.telethon_connected = False
                return

            state.telethon_connected = True
            src_info = state.active_trx_source_info()
            print(
                f"[TELETHON] Listening live to {src_info['label']} "
                f"(chat_id={TRX_SOURCE_CHANNEL_ID}, topic_id={src_info['topic_id']})...",
                flush=True,
            )

            @tg_client.on(events.NewMessage(chats=TRX_SOURCE_CHANNEL_ID))
            async def _on_trx_channel_msg(event: events.NewMessage.Event) -> None:
                if state.active_game != "TRX":
                    return
                if event.chat_id != TRX_SOURCE_CHANNEL_ID:
                    return
                target_topic_id = state.active_trx_topic_id()
                topic_id = _extract_topic_id(event)
                if topic_id != target_topic_id:
                    return

                txt = event.raw_text or ""
                if not txt.strip():
                    return

                if _is_trx_win_message(txt):
                    if not state.trx_armed_by_win or state.trx_has_active_signal:
                        state.trx_armed_by_win = True
                        state.trx_has_active_signal = False
                        state.trx_win_queue.put_nowait(time.time())
                        print(f"[TELETHON_WIN] src={state.trx_signal_source} topic={topic_id} WIN queued (armed & window closed).", flush=True)
                    return

                parsed = _parse_trx_signal_text(txt)
                if parsed:
                    if state.trx_has_active_signal:
                        state.trx_has_active_signal = False
                        state.trx_loss_queue.put_nowait(time.time())
                    suffix, side = parsed
                    if state.trx_armed_by_win:
                        state.trx_has_active_signal = True
                    state.trx_signal_queue.put_nowait({
                        "issue_suffix": suffix,
                        "side": side,
                        "received_at": time.time(),
                    })
                    print(
                        f"[TELETHON_RX] src={state.trx_signal_source} topic={topic_id} queued suffix={suffix} side={side} armed={state.trx_armed_by_win} active_game={state.active_game}",
                        flush=True,
                    )
                    return

                if _is_trx_waiting_message(txt):
                    if state.trx_has_active_signal:
                        state.trx_has_active_signal = False
                        state.trx_loss_queue.put_nowait(time.time())
                        print(f"[TELETHON_WAIT] src={state.trx_signal_source} topic={topic_id} active signal closed as LOSS on Waiting message.", flush=True)
                    return

            await tg_client.run_until_disconnected()
        except asyncio.CancelledError:
            if tg_client is not None:
                await tg_client.disconnect()
            break
        except Exception as exc:
            state.telethon_connected = False
            print(f"[TELETHON_ERR] {type(exc).__name__}: {exc} (retrying in 5s)", flush=True)
            if tg_client is not None:
                try:
                    await tg_client.disconnect()
                except Exception:
                    pass
            await asyncio.sleep(5.0)


# --- Telegram Handlers ---

async def _set_trx_signal_source(update: Update, source_key: str) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()

    key = (source_key or "").strip().lower()
    if key not in TRX_SIGNAL_SOURCES:
        key = "mistake"

    state.trx_signal_source = key
    state.reset_trx_cycle(require_initial_win=True)
    info = state.active_trx_source_info()
    print(f"[SIGSRC_SET] source={state.trx_signal_source} topic_id={info['topic_id']}", flush=True)
    wait_note = " | Waiting for 1st WIN" if state.active_game == "TRX" else ""

    if update.message:
        await update.message.reply_text(
            f"{E_SIGNAL} TRX Signal Source: {info['label']} (Topic #{info['topic_id']}){wait_note}",
            reply_markup=_reply_keyboard(),
        )


async def cmd_trxsrc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args[0] if context.args else "").strip().lower()
    if arg in ("pioneer", "pioneer plus", "pioneer_plus", "886109"):
        await _set_trx_signal_source(update, "pioneer")
    elif arg in ("mistake", "mistake 51", "mistake_51", "886107"):
        await _set_trx_signal_source(update, "mistake")
    else:
        next_key = "pioneer" if state.trx_signal_source == "mistake" else "mistake"
        await _set_trx_signal_source(update, next_key)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"{E_ROBOT} Bot Ready (WINGO 30S / TRX Direct Bet).",
            reply_markup=_reply_keyboard(),
        )


async def cmd_login(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.awaiting_username = True
    state.awaiting_password = False
    state.awaiting_target_amount = False
    state.temp_username = ""
    if update.message:
        await update.message.reply_text(
            "Enter Username / Phone (Example: 959682555335):",
            reply_markup=_reply_keyboard(),
        )


async def cmd_balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    if not update.message:
        return
    if state.mode == "VIRTUAL":
        res_txt = f" | Reserve: {state.reserved_balance:,.2f}" if state.reserved_balance > 0 else ""
        await update.message.reply_text(
            f"VIRTUAL Balance: {state.virtual_balance:,.2f}{res_txt}",
            reply_markup=_reply_keyboard(),
        )
        return

    ok, bal, note = await _fetch_real_balance_cached(force=False)
    if ok:
        suffix = f" ({note})" if note else ""
        res_txt = f" | Reserve: {state.reserved_balance:,.2f}" if state.reserved_balance > 0 else ""
        await update.message.reply_text(
            f"REAL Balance: {bal:,.2f}{res_txt}{suffix}",
            reply_markup=_reply_keyboard(),
        )
    else:
        await update.message.reply_text(
            f"Balance error: {note}",
            reply_markup=_reply_keyboard(),
        )


async def cmd_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    if update.message:
        await update.message.reply_text(_format_info_text(), reply_markup=_reply_keyboard())


async def cmd_real(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.mode = "REAL"
    state.block_armed_by_loss = not state.b0_gate_on
    _close_submenus()
    if update.message:
        b0_desc = (
            f"B0: Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1"
            if state.b0_gate_on
            else "B0 Gate OFF: Direct B1 (L1) enabled"
        )
        await update.message.reply_text(
            f"Switched to REAL mode ({b0_desc}).",
            reply_markup=_reply_keyboard(),
        )


async def cmd_virtual(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.mode = "VIRTUAL"
    _close_submenus()
    if update.message:
        await update.message.reply_text("Switched to VIRTUAL mode.", reply_markup=_reply_keyboard())


async def _set_bet_direction(update: Update, direction: str) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.bet_direction = "REVERSE" if direction == "REVERSE" else "FOLLOW"
    state.consecutive_lost_blocks = 0
    state.flip_direction_on_next_block = False
    if state.bet_direction == "REVERSE":
        label = f"ပြောင်းပြန်ယူ bet မည် (REVERSE | လက်ရှိ BetL{state.rev_level})"
    else:
        label = f"အတည့်ယူ bet မည် (FOLLOW | လက်ရှိ SigL{state.current_level})"
    if update.message:
        await update.message.reply_text(
            f"{E_TARGET} Signal Bet Mode: {label}",
            reply_markup=_reply_keyboard(),
        )


async def _toggle_auto_flip_2blocks(update: Update, enable: Optional[bool] = None) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.auto_flip_2blocks = (not state.auto_flip_2blocks) if enable is None else bool(enable)
    state.consecutive_lost_blocks = 0
    state.flip_direction_on_next_block = False
    status_txt = (
        f"ON (Block {BLOCKS_TO_FLIP_DIRECTION} ခု ရှုံးပြီး {REQUIRED_WINS_TO_ADVANCE_OR_RESET} win စောင့်ကာ နောက် block တက်ရင် FOLLOW <-> REVERSE ပြောင်းမည်)"
        if state.auto_flip_2blocks
        else "OFF (Block 2 ခု ရှုံးလည်း direction မပြောင်းဘဲ လက်ရှိ side အတိုင်း ဆက်ထိုးမည်)"
    )
    if update.message:
        await update.message.reply_text(
            f"{E_TARGET} Auto-Flip (2 Blocks Lost): {status_txt}",
            reply_markup=_reply_keyboard(),
        )


async def _toggle_b0_gate(update: Update, enable: Optional[bool] = None) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.b0_gate_on = (not state.b0_gate_on) if enable is None else bool(enable)
    if state.b0_gate_on:
        state.block_armed_by_loss = False
        status_txt = (
            f"ON (REAL mode မှာ B0 gate ဖွင့်ထားသည် — L{state.level_max} ရှုံးပြီး "
            f"{REQUIRED_WINS_TO_ADVANCE_OR_RESET} win စောင့်မှ B1 စမည်)"
        )
    else:
        state.block_armed_by_loss = True
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.resume_b1_after_5_wins = False
        status_txt = "OFF (B0 gate ပိတ်ထားသည် — 5 win မစောင့်ဘဲ B1/L1 ကနေ တိုက်ရိုက် bet ခွင့်ပြုမည်)"
    if update.message:
        await update.message.reply_text(
            f"{E_TARGET} Block 0 Gate: {status_txt}",
            reply_markup=_reply_keyboard(),
        )


async def cmd_follow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _set_bet_direction(update, "FOLLOW")


async def cmd_reverse(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _set_bet_direction(update, "REVERSE")


async def cmd_autobet_on(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    if state.mode == "REAL":
        await _fetch_real_balance_cached(force=True)
    if state.target_balance is not None and state.active_balance() >= state.target_balance:
        state.auto_bet_on = False
        if update.message:
            await update.message.reply_text(
                f"{E_TARGET} Current balance ({state.active_balance():,.2f}) already reached target ({state.target_balance:,.2f}). Set a higher target or turn Target OFF first.",
                reply_markup=_reply_keyboard(),
            )
        return

    state.auto_bet_on = True
    if state.mode == "REAL":
        state.block_armed_by_loss = not state.b0_gate_on
    state.resume_b1_after_5_wins = False
    state.waiting_for_5_wins = False
    state.signal_win_streak = 0
    state.block_wins_count = 0
    state.consecutive_lost_blocks = 0
    state.flip_direction_on_next_block = False
    if state.active_game == "TRX":
        state.reset_trx_cycle(require_initial_win=True)
    else:
        state.current_level = 1
        state.rev_level = 1
    if update.message:
        extra = ""
        if state.mode == "REAL":
            extra += (
                f" | B0: Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1"
                if state.b0_gate_on
                else " | B0 Gate: OFF"
            )
        if state.active_game == "TRX":
            extra += " | Waiting for 1st WIN"
        await update.message.reply_text(
            f"{E_WIN} Auto-Bet STARTED ({state.active_game} | {state.mode} | {state.bet_direction} | Flip2B: {'ON' if state.auto_flip_2blocks else 'OFF'} | B0: {'ON' if state.b0_gate_on else 'OFF'} | Range {state.range_label} | B{state.block_index + 1} | L{state.active_bet_level()}){extra}.",
            reply_markup=_reply_keyboard(),
        )


async def cmd_autobet_off(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.auto_bet_on = False
    if update.message:
        await update.message.reply_text(f"{E_STOP} Auto-Bet STOPPED.", reply_markup=_reply_keyboard())


async def on_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)

    raw = update.message.text.strip()
    low = raw.lower()

    if state.awaiting_target_amount:
        state.awaiting_target_amount = False
        cleaned = raw.replace(",", "").strip()
        if cleaned.lower() in ("off", "none", "0", "cancel"):
            state.target_balance = None
            await update.message.reply_text("Target Balance: OFF", reply_markup=_reply_keyboard())
            return
        try:
            val = float(cleaned)
            if val <= 0:
                state.target_balance = None
                await update.message.reply_text("Target Balance: OFF", reply_markup=_reply_keyboard())
            else:
                state.target_balance = round(val, 2)
                await update.message.reply_text(
                    f"{E_TARGET} Target Balance set to {state.target_balance:,.2f}. Bot will auto-stop when balance reaches {state.target_balance:,.2f}.",
                    reply_markup=_reply_keyboard(),
                )
        except ValueError:
            await update.message.reply_text(
                "Invalid amount. Enter a number like 70000 or 'off':",
                reply_markup=_reply_keyboard(),
            )
        return

    if state.awaiting_username:
        state.temp_username = raw
        state.awaiting_username = False
        state.awaiting_password = True
        await update.message.reply_text(
            f"Username: {raw}\nPlease enter your Password:",
            reply_markup=_reply_keyboard(),
        )
        return

    if state.awaiting_password:
        pwd = raw
        uname = state.temp_username
        state.awaiting_password = False
        state.temp_username = ""
        ok, msg = await state.client.login(uname, pwd)
        if ok:
            await update.message.reply_text(f"Login successful ({uname}).", reply_markup=_reply_keyboard())
        else:
            await update.message.reply_text(f"Login failed: {msg}", reply_markup=_reply_keyboard())
        return

    if low == "mode":
        _close_submenus()
        state.mode_menu_open = True
        await update.message.reply_text(
            f"Select Mode (Current: {state.mode}):",
            reply_markup=_reply_keyboard(),
        )
    elif low == "range":
        _close_submenus()
        state.range_menu_open = True
        await update.message.reply_text(
            f"Select Range (Current: {state.range_label}):",
            reply_markup=_reply_keyboard(),
        )
    elif low.startswith("sigsrc") or low in ("mistake", "pioneer", "pioneer plus"):
        print(f"[SIGSRC_BTN] raw={raw!r} current={state.trx_signal_source}", flush=True)
        if low in ("pioneer", "pioneer plus"):
            await _set_trx_signal_source(update, "pioneer")
        elif low == "mistake":
            await _set_trx_signal_source(update, "mistake")
        else:
            next_key = "mistake" if state.trx_signal_source == "pioneer" else "pioneer"
            await _set_trx_signal_source(update, next_key)
    elif low.startswith("sig:") or low in ("follow", "reverse", "အတည့်", "ပြောင်းပြန်"):
        if low.startswith("sig:"):
            next_dir = "FOLLOW" if state.bet_direction == "REVERSE" else "REVERSE"
            await _set_bet_direction(update, next_dir)
        elif "reverse" in low or "ပြောင်းပြန်" in low:
            await _set_bet_direction(update, "REVERSE")
        else:
            await _set_bet_direction(update, "FOLLOW")
    elif low.startswith("flip2b") or low in ("flip on", "flip off", "autoflip"):
        if low.endswith("on"):
            await _toggle_auto_flip_2blocks(update, True)
        elif low.endswith("off"):
            await _toggle_auto_flip_2blocks(update, False)
        else:
            await _toggle_auto_flip_2blocks(update, None)
    elif low.startswith("b0") or low in ("block0", "block 0", "b0 on", "b0 off"):
        if low.endswith("on"):
            await _toggle_b0_gate(update, True)
        elif low.endswith("off"):
            await _toggle_b0_gate(update, False)
        else:
            await _toggle_b0_gate(update, None)
    elif raw in RANGE_OPTIONS:
        l_min, l_max = RANGE_OPTIONS[raw]
        state.range_label = raw
        state.level_min = l_min
        state.level_max = l_max
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        _close_submenus()
        await update.message.reply_text(
            f"Range updated: {state.range_label} (Bet on L{l_min}-L{l_max}; >L{l_max} waits {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins -> next Block)",
            reply_markup=_reply_keyboard(),
        )
    elif low == "back":
        _close_submenus()
        await update.message.reply_text("Main menu:", reply_markup=_reply_keyboard())
    elif low == "login":
        await cmd_login(update, context)
    elif low == "balance":
        await cmd_balance(update, context)
    elif low == "info":
        await cmd_info(update, context)
    elif low == "real":
        await cmd_real(update, context)
    elif low == "virtual":
        await cmd_virtual(update, context)
    elif low in ("start", "autobet on", "run"):
        await cmd_autobet_on(update, context)
    elif low in ("stop", "autobet off"):
        await cmd_autobet_off(update, context)
    elif low.startswith("split"):
        _, msg = await _toggle_split_50_50(None)
        await update.message.reply_text(msg, reply_markup=_reply_keyboard())
    elif low == "rebalance":
        _, msg = await _perform_rebalance(reset_block=True)
        await update.message.reply_text(msg, reply_markup=_reply_keyboard())
    elif low == "reset":
        state.current_level = 1
        state.rev_level = 1
        state.block_index = 0
        state.block_steps = [row[:] for row in DEFAULT_BLOCK_STEPS]
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.resume_b1_after_5_wins = False
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
        state.block_armed_by_loss = not state.b0_gate_on
        state.reserved_balance = 0.0
        state.split_active = False
        state.net_pnl = 0.0
        state.wins = 0
        state.losses = 0
        state.reset_trx_cycle(require_initial_win=True)
        state.last_rebalance_balance = state.active_balance()
        await update.message.reply_text("State reset.", reply_markup=_reply_keyboard())
    elif low.startswith("target"):
        state.awaiting_target_amount = True
        cur_t = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
        await update.message.reply_text(
            f"{E_TARGET} Current Target Balance: {cur_t}\nEnter target balance amount (Example: 70000) or 'off' to disable:",
            reply_markup=_reply_keyboard(),
        )
    elif low.startswith("wingo"):
        state.active_game = "WINGO"
        await update.message.reply_text("Active game: WINGO 30S (TRX paused)", reply_markup=_reply_keyboard())
    elif low.startswith("trx"):
        state.active_game = "TRX"
        conn_note = "Connected" if state.telethon_connected else "Connecting..."
        src_info = state.active_trx_source_info()
        await update.message.reply_text(
            f"Active game: TRX Direct Bet ({src_info['short']} #{src_info['topic_id']} | {conn_note} | WINGO paused)",
            reply_markup=_reply_keyboard(),
        )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    if query.message and query.message.chat:
        state.chat_ids.add(query.message.chat.id)

    data = query.data or ""
    if not query.message:
        return

    if data == "cmd_login":
        state.awaiting_username = True
        state.awaiting_password = False
        state.temp_username = ""
        await query.message.reply_text("Enter Username / Phone (Example: 959682555335):")
    elif data == "cmd_balance":
        if state.mode == "VIRTUAL":
            await query.message.reply_text(f"VIRTUAL Balance: {state.virtual_balance:,.2f}")
        else:
            ok, bal, note = await _fetch_real_balance_cached(force=False)
            if ok:
                suffix = f" ({note})" if note else ""
                await query.message.reply_text(f"REAL Balance: {bal:,.2f}{suffix}")
            else:
                await query.message.reply_text(f"Balance error: {note}")
    elif data == "cmd_info":
        await query.message.reply_text(_format_info_text())
    elif data == "cmd_toggle_mode":
        state.mode = "REAL" if state.mode == "VIRTUAL" else "VIRTUAL"
        if state.mode == "REAL":
            state.block_armed_by_loss = not state.b0_gate_on
        await query.message.reply_text(f"Switched to {state.mode} mode.", reply_markup=_reply_keyboard())
    elif data == "cmd_toggle_direction":
        state.bet_direction = "REVERSE" if state.bet_direction == "FOLLOW" else "FOLLOW"
        await query.message.reply_text(f"Signal Bet Mode: {state.bet_direction}", reply_markup=_reply_keyboard())
    elif data == "cmd_toggle_flip2b":
        state.auto_flip_2blocks = not state.auto_flip_2blocks
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
        await query.message.reply_text(
            f"Auto-Flip (2B): {'ON' if state.auto_flip_2blocks else 'OFF'}",
            reply_markup=_reply_keyboard(),
        )
    elif data == "cmd_toggle_b0":
        state.b0_gate_on = not state.b0_gate_on
        if state.b0_gate_on:
            state.block_armed_by_loss = False
        else:
            state.block_armed_by_loss = True
            state.waiting_for_5_wins = False
            state.signal_win_streak = 0
            state.resume_b1_after_5_wins = False
        await query.message.reply_text(
            f"B0 Gate: {'ON' if state.b0_gate_on else 'OFF'}",
            reply_markup=_reply_keyboard(),
        )
    elif data == "cmd_toggle_trx_source":
        next_key = "pioneer" if state.trx_signal_source == "mistake" else "mistake"
        state.trx_signal_source = next_key
        state.reset_trx_cycle(require_initial_win=True)
        info = state.active_trx_source_info()
        await query.message.reply_text(
            f"TRX Signal Source: {info['label']} (Topic #{info['topic_id']})",
            reply_markup=_reply_keyboard(),
        )
    elif data == "cmd_toggle_autobet":
        state.auto_bet_on = not state.auto_bet_on
        if state.auto_bet_on:
            if state.mode == "REAL":
                state.block_armed_by_loss = not state.b0_gate_on
            if state.active_game == "TRX":
                state.reset_trx_cycle(require_initial_win=True)
            else:
                state.current_level = 1
                state.rev_level = 1
        await query.message.reply_text(
            f"Auto-Bet: {'RUN' if state.auto_bet_on else 'STOP'}",
            reply_markup=_reply_keyboard(),
        )
    elif data == "cmd_toggle_signal":
        state.signal_on = not state.signal_on
        await query.message.reply_text(f"Signal: {'ON' if state.signal_on else 'OFF'}")


# --- Web Server (Render port binding + health check + optional webhook backup) ---

async def _health_handler(request: web.Request) -> web.Response:
    return web.Response(text="OK")


async def _trx_signal_webhook(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "invalid json"}, status=400)

    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "invalid payload"}, status=400)

    secret = str(body.get("secret") or request.headers.get("X-Webhook-Secret") or "").strip()
    if TRX_WEBHOOK_SECRET and secret != TRX_WEBHOOK_SECRET:
        return web.json_response({"ok": False, "error": "unauthorized"}, status=401)

    kind = str(body.get("kind") or body.get("event") or "signal").strip().lower()
    raw_text = str(body.get("raw_text") or "")

    if kind == "win" or (raw_text and _is_trx_win_message(raw_text)):
        if not state.trx_armed_by_win or state.trx_has_active_signal:
            state.trx_armed_by_win = True
            state.trx_has_active_signal = False
            state.trx_win_queue.put_nowait(time.time())
        return web.json_response({"ok": True, "event": "win", "active_game": state.active_game})

    if raw_text and _is_trx_waiting_message(raw_text):
        if state.trx_has_active_signal:
            state.trx_has_active_signal = False
            state.trx_loss_queue.put_nowait(time.time())
        return web.json_response({"ok": True, "event": "waiting_loss", "active_game": state.active_game})

    suffix = "".join(ch for ch in str(body.get("issue_suffix") or body.get("issue") or "") if ch.isdigit())
    side = str(body.get("side") or "").strip().upper()

    if (not suffix or side not in ("B", "S")) and raw_text:
        parsed = _parse_trx_signal_text(raw_text)
        if parsed:
            suffix, side = parsed

    if not suffix or side not in ("B", "S"):
        return web.json_response({"ok": False, "error": "missing issue_suffix or side"}, status=400)

    if state.trx_has_active_signal:
        state.trx_has_active_signal = False
        state.trx_loss_queue.put_nowait(time.time())
    if state.trx_armed_by_win:
        state.trx_has_active_signal = True
    state.trx_signal_queue.put_nowait({
        "issue_suffix": suffix,
        "side": side,
        "received_at": time.time(),
    })
    return web.json_response({"ok": True, "suffix": suffix, "side": side, "active_game": state.active_game})


async def _run_all() -> None:
    if not AUTO_BET_BOT_TOKEN:
        raise RuntimeError("Missing AUTO_BET_BOT_TOKEN / BOT_TOKEN environment variable.")

    app = Application.builder().token(AUTO_BET_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("login", cmd_login))
    app.add_handler(CommandHandler("balance", cmd_balance))
    app.add_handler(CommandHandler("info", cmd_info))
    app.add_handler(CommandHandler("real", cmd_real))
    app.add_handler(CommandHandler("virtual", cmd_virtual))
    app.add_handler(CommandHandler("follow", cmd_follow))
    app.add_handler(CommandHandler("reverse", cmd_reverse))
    app.add_handler(CommandHandler("trxsrc", cmd_trxsrc))
    app.add_handler(CommandHandler("startbet", cmd_autobet_on))
    app.add_handler(CommandHandler("stopbet", cmd_autobet_off))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))

    port = int(os.getenv("PORT", "10000"))
    web_app = web.Application()
    web_app.router.add_get("/", _health_handler)
    web_app.router.add_get("/health", _health_handler)
    web_app.router.add_post("/trx-signal", _trx_signal_webhook)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"[BOOT] Web server listening on port {port}.", flush=True)

    await app.initialize()
    await app.start()
    await app.bot.delete_webhook(drop_pending_updates=True)
    if app.updater:
        await app.updater.start_polling(drop_pending_updates=True)

    login_note = ""
    if BOT_USERNAME and BOT_PASSWORD:
        ok_login, login_msg = await state.client.login(BOT_USERNAME, BOT_PASSWORD)
        login_note = f"\nAuto-Login ({BOT_USERNAME}): {'OK' if ok_login else f'FAIL ({login_msg})'}"
        if ok_login and state.mode == "REAL":
            ok_bal, bal_val, _ = await _fetch_real_balance_cached(force=True)
            if ok_bal:
                state.block_steps = _compute_block_steps_from_balance(bal_val)
                state.last_rebalance_balance = bal_val
        print(f"[BOOT_LOGIN] user={BOT_USERNAME} ok={ok_login} msg={login_msg!r}", flush=True)

    if state.auto_bet_on:
        if state.mode == "REAL":
            state.block_armed_by_loss = not state.b0_gate_on
        if state.active_game == "TRX":
            state.reset_trx_cycle(require_initial_win=True)
        print(f"[BOOT_AUTO_BET] Auto-Bet enabled on boot ({state.active_game} | {state.mode}).", flush=True)
        extra = f" | {state.active_trx_source_info()['short']} | Waiting for 1st WIN" if state.active_game == "TRX" else ""
        await _send_bet_log(
            app,
            f"{E_ROBOT} Bot Restarted & Auto-Bet STARTED ({state.active_game} | {state.mode} | {state.bet_direction} | Flip2B: {'ON' if state.auto_flip_2blocks else 'OFF'} | B0: {'ON' if state.b0_gate_on else 'OFF'} | Range {state.range_label} | B{state.block_index + 1}){extra}{login_note}",
        )

    wingo_task = asyncio.create_task(_wingo_poll_loop(app))
    trx_task = asyncio.create_task(_trx_signal_dispatcher_loop(app))
    telethon_task = asyncio.create_task(_telethon_listener_loop())

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        wingo_task.cancel()
        trx_task.cancel()
        telethon_task.cancel()
        if app.updater:
            await app.updater.stop()
        await app.stop()
        await app.shutdown()
        if _signal_bot is not None:
            try:
                await _signal_bot.shutdown()
            except Exception:
                pass
        await state.client.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(_run_all())
