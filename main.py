import asyncio
import math
import os
import re
import random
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
E_ALERT = "\U0001f6a8"

WINGO_TYPE_ID = 30
TRX_TYPE_ID = 13
WINGO_POLL_INTERVAL = float(os.getenv("WINGO_POLL_INTERVAL", os.getenv("POLL_INTERVAL", "1.0")))
BET_DELAY_SEC = max(0.0, float(os.getenv("BET_DELAY_SEC", "3.0")))
TRX_WEBHOOK_SECRET = os.getenv("TRX_WEBHOOK_SECRET", "").strip()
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
TG_API_ID = int(os.getenv("TG_API_ID", "0") or "0")
TG_API_HASH = os.getenv("TG_API_HASH", "").strip()
TG_SESSION_STRING = os.getenv("TG_SESSION_STRING", "").strip()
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

DEFAULT_BLOCK_STEPS_4: List[List[int]] = [
    [100, 200, 400],
    [200, 400, 800],
    [400, 800, 1600],
    [800, 1600, 3200],
]
DEFAULT_BLOCK_STEPS_3: List[List[int]] = [
    [100, 200, 400],
    [200, 400, 800],
    [400, 800, 1600],
]

TOTAL_AGENTS_COUNT = 2000
# Meta vote is an ensemble output, not one of the 2,000 independent strategy agents.
META_AGENT_ID = TOTAL_AGENTS_COUNT + 1

# Sniper triggers when an agent reaches vB10 (0-based index 9 => REAL B1).
# Virtual blocks are uncapped and remain independent of the REAL follower state.
SNIPER_TRIGGER_VBLOCK_INDEX = 9  # 0-based index 9 == vB10 -> R:B1 (index 0)

RANGE_OPTIONS: Dict[str, Tuple[int, int]] = {
    "1-3": (1, 3),
    "2-4": (2, 4),
    "3-5": (3, 5),
    "4-6": (4, 6),
    "5-7": (5, 7),
}
REQUIRED_WINS_TO_ADVANCE_OR_RESET = 5
BLOCKS_TO_FLIP_DIRECTION = 2

BASE_29_STRATEGY_NAMES: List[str] = [
    "A001 Follow Last-1",
    "A002 Follow 2-Streak",
    "A003 Follow 3-Streak",
    "A004 Maj Last-5",
    "A005 Maj Last-10",
    "A006 Weighted Trend-8",
    "A007 Anti Last-1",
    "A008 Break 2-Streak",
    "A009 Break 3-Streak",
    "A010 Break 4-Streak",
    "A011 MeanRev 10 (70%)",
    "A012 MeanRev 20 (65%)",
    "A013 ZigZag Chop",
    "A014 Pair BB/SS",
    "A015 2-Gram Match",
    "A016 3-Gram Match",
    "A017 4-Gram Match",
    "A018 Mirror Sym-6",
    "A019 LastDigit Markov",
    "A020 Sum3 Parity",
    "A021 DigitAvg5 MeanRev",
    "A022 Prime vs Comp",
    "A023 Extreme Digit Rebound",
    "A024 Odd-Big Cross",
    "A025 CTW Tree",
    "A026 5D-ESN Reservoir",
    "A027 Beta-Bayes Post",
    "A028 Entropy Regime",
    "A029 Z-Score Dev",
]


def _build_unique_2000_strategies() -> List[Tuple[str, Dict[str, Any]]]:
    """Build exactly 2,000 independently tracked strategy agents.

    The first 29 retain the original hand-written algorithms. The remaining
    agents use distinct feature/decision formula combinations. Each generated
    family has a unique formula signature; no Meta voter is counted as an agent.
    """
    strategies: List[Tuple[str, Dict[str, Any]]] = []
    seen_signatures: set[Tuple[Any, ...]] = set()

    for idx in range(1, 30):
        base_name = BASE_29_STRATEGY_NAMES[idx - 1]
        label = base_name.split(" ", 1)[1] if " " in base_name else base_name
        sig = ("base", idx)
        seen_signatures.add(sig)
        strategies.append((f"A{idx:03d} {label}", {"kind": "base", "base_id": idx, "sig": sig}))

    # Each feature and decision operator is materially different. Formula ID,
    # window, threshold, coefficient, and tie policy are part of the executable
    # formula, not decorative labels.
    feature_names = [
        "big_small_balance", "digit_sum", "digit_product", "digit_range",
        "odd_even_balance", "prime_composite_balance", "high_low_balance",
        "adjacent_delta", "alternation_score", "run_length_pressure",
        "weighted_digit_mean", "weighted_side_momentum", "lag_correlation",
        "transition_bias", "modular_residue", "local_entropy",
    ]
    decision_names = [
        "positive_threshold", "negative_threshold", "mean_reversion",
        "momentum", "parity_gate", "modulo_gate", "quadratic_gate",
        "sign_switch", "deadband_follow", "deadband_reverse",
        "rank_gate", "phase_gate",
    ]

    for agent_num in range(30, TOTAL_AGENTS_COUNT + 1):
        fid = agent_num - 30
        feature_id = fid % len(feature_names)
        decision_id = (fid // len(feature_names)) % len(decision_names)
        window = 3 + ((fid * 7 + 5) % 38)          # 3..40
        threshold = 0.08 + (((fid * 13) % 33) / 100.0)
        coefficient = 0.35 + (((fid * 17) % 61) / 100.0)
        modulus = 2 + ((fid * 11) % 9)             # 2..10
        tie_mode = fid % 4
        bias = ((fid * 19) % 101 - 50) / 100.0
        sig = ("formula", feature_id, decision_id, window, round(threshold, 2),
               round(coefficient, 2), modulus, tie_mode, round(bias, 2), fid)
        if sig in seen_signatures:
            raise RuntimeError(f"Duplicate strategy formula signature: {sig}")
        seen_signatures.add(sig)
        family = f"{feature_names[feature_id]}__{decision_names[decision_id]}__F{fid:04d}"
        label = f"A{agent_num:03d} {family}"
        strategies.append((label, {
            "kind": "formula", "family": family, "feature_id": feature_id,
            "decision_id": decision_id, "window": window,
            "threshold": threshold, "coefficient": coefficient,
            "modulus": modulus, "tie_mode": tie_mode, "bias": bias,
            "formula_id": fid, "sig": sig,
        }))

    if len(strategies) != TOTAL_AGENTS_COUNT or len(seen_signatures) != TOTAL_AGENTS_COUNT:
        raise RuntimeError("Strategy factory did not produce exactly 2,000 unique strategies")
    return strategies

STRATEGY_DEFS: List[Tuple[str, Dict[str, Any]]] = _build_unique_2000_strategies()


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


def _compute_block_steps_from_balance(balance: float, num_blocks: int = 4) -> List[List[int]]:
    n_blk = 3 if num_blocks == 3 else 4
    default_rows = DEFAULT_BLOCK_STEPS_3 if n_blk == 3 else DEFAULT_BLOCK_STEPS_4
    block_weights = [1, 2, 4] if n_blk == 3 else [1, 2, 4, 8]
    step_mults = [1, 2, 4]
    total_div = sum(block_weights) * sum(step_mults)  # 49 for 3 blocks, 105 for 4 blocks
    min_bal = total_div * 100

    if balance < min_bal:
        return [row[:] for row in default_rows]

    k = max(1, int(balance // min_bal))
    base_x = k * 100
    result: List[List[int]] = []
    for bw in block_weights:
        block_x = base_x * bw
        row = [int(block_x * m) for m in step_mults]
        result.append(row)
    return result


class VirtualAgentState:
    def __init__(self, agent_id: int, name: str) -> None:
        self.agent_id: int = agent_id
        self.code: str = f"A{agent_id:03d}"
        self.name: str = name
        self.block_index: int = 0  # 0 => vB1, 9 => vB10, 10 => vB11, uncapped on losses
        self.level: int = 1
        self.wins_in_block: int = 0
        self.waiting_for_5_wins: bool = False
        self.win_streak_wait: int = 0
        self.pending_block_target: int = 0
        self.total_wins: int = 0
        self.total_losses: int = 0
        self.last_side: str = "B"
        self.pending_issue: str = ""
        self.pending_side: str = "B"
        self.pending_level: int = 1
        self.pending_in_range: bool = False
        self.pending_recovery: bool = False

    def reset_to_vb1(self) -> None:
        self.block_index = 0
        self.level = 1
        self.wins_in_block = 0
        self.waiting_for_5_wins = False
        self.win_streak_wait = 0
        self.pending_block_target = 0

    def win_rate_pct(self) -> int:
        tot = self.total_wins + self.total_losses
        if tot <= 0:
            return 50
        return int(round((self.total_wins / tot) * 100))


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
        self.auto_flip_2blocks: bool = True
        self.b0_gate_on: bool = False
        self.mode_menu_open: bool = False
        self.range_menu_open: bool = False

        # REAL block count toggle: 3 or 4 blocks
        self.real_block_count: int = 4

        self.virtual_balance: float = 10_000_000.0
        self.real_balance: float = 0.0
        self.cached_real_balance: Optional[float] = None
        self.cached_real_balance_at: float = 0.0
        self.last_rebalance_balance: float = 10_000_000.0

        self.reserved_balance: float = 0.0
        self.split_active: bool = False
        self.block_armed_by_loss: bool = True

        self.net_pnl: float = 0.0
        self.target_balance: Optional[float] = None
        self.awaiting_target_amount: bool = False

        self.range_label: str = "2-4"
        self.level_min: int = 2
        self.level_max: int = 4
        self.current_level: int = 1
        self.rev_level: int = 1
        self.block_index: int = 0
        self.block_steps: List[List[int]] = [row[:] for row in DEFAULT_BLOCK_STEPS_4]

        self.waiting_for_5_wins: bool = False
        self.signal_win_streak: int = 0
        self.pending_block_target_after_5_wins: int = 0
        self.resume_b1_after_5_wins: bool = False
        self.consecutive_lost_blocks: int = 0
        self.flip_direction_on_next_block: bool = False
        self.block_wins_count: int = 0

        # Sniper / 2,000-Agent state for WINGO REAL mode (triggers at vB10 -> R:B1)
        self.agents: List[VirtualAgentState] = [
            VirtualAgentState(i + 1, STRATEGY_DEFS[i][0]) for i in range(TOTAL_AGENTS_COUNT)
        ]
        self.sniper_active: bool = False
        self.sniper_agent_id: Optional[int] = None
        self.sniper_origin_vb_idx: int = -1  # selected agent block is rebased to REAL B1
        self.sniper_last_vb_idx: int = -1
        self.sniper_last_signal_side: str = "B"
        self.sniper_last_signal_issue: str = ""

        self.last_seen_issue: str = ""
        self.last_sent_signal_issue: str = ""
        self.pending_bet: Optional[Dict[str, Any]] = None
        self.pending_signal: Optional[Dict[str, Any]] = None

        # TRX external signal state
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

    def max_real_block_index(self) -> int:
        return (3 if self.real_block_count == 3 else 4) - 1

    def reset_sniper_cycle(self, reset_sniper_agent_to_vb1: bool = False) -> None:
        if reset_sniper_agent_to_vb1 and self.sniper_agent_id is not None:
            ag = self.get_agent(self.sniper_agent_id)
            if ag is not None:
                ag.reset_to_vb1()
        self.sniper_active = False
        self.sniper_agent_id = None
        self.sniper_origin_vb_idx = -1
        self.sniper_last_vb_idx = -1
        self.sniper_last_signal_side = "B"
        self.sniper_last_signal_issue = ""
        self.block_index = 0
        self.current_level = 1
        self.rev_level = 1
        self.block_wins_count = 0
        self.waiting_for_5_wins = False
        self.signal_win_streak = 0
        self.consecutive_lost_blocks = 0
        self.flip_direction_on_next_block = False

    def get_agent(self, agent_id: Optional[int]) -> Optional[VirtualAgentState]:
        if agent_id is None:
            return None
        idx = agent_id - 1
        if 0 <= idx < len(self.agents):
            return self.agents[idx]
        return None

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

    @staticmethod
    def _extract_ordered_seq(items: List[Dict[str, Any]]) -> Tuple[List[int], List[str]]:
        if not isinstance(items, list) or not items:
            return [], []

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
        bs_seq = ["B" if d >= 5 else "S" for d in seq]
        return seq, bs_seq

    def _predict_single_agent(self, agent_id: int, seq: List[int], bs_seq: List[str], meta_side: str) -> str:
        n = len(bs_seq)
        if n == 0:
            return "B"
        last_bs = bs_seq[-1]
        opp_bs = "S" if last_bs == "B" else "B"

        def _streak_len() -> int:
            c = 1
            for i in range(n - 1, 0, -1):
                if bs_seq[i] == bs_seq[i - 1]:
                    c += 1
                else:
                    break
            return c

        _, spec = STRATEGY_DEFS[agent_id - 1]
        kind = spec.get("kind")

        if kind == "meta":
            return meta_side

        if kind == "base":
            bid = int(spec.get("base_id", 1))
            if bid == 1:
                return last_bs
            if bid == 2:
                return last_bs if _streak_len() >= 2 else opp_bs
            if bid == 3:
                return last_bs if _streak_len() >= 3 else opp_bs
            if bid == 4:
                w = bs_seq[-5:]
                return "B" if w.count("B") >= w.count("S") else "S"
            if bid == 5:
                w = bs_seq[-10:]
                return "B" if w.count("B") >= w.count("S") else "S"
            if bid == 6:
                w = bs_seq[-8:]
                sb = sum((0.85 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "B")
                ss = sum((0.85 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "S")
                return "B" if sb >= ss else "S"
            if bid == 7:
                return opp_bs
            if bid == 8:
                return opp_bs if _streak_len() >= 2 else last_bs
            if bid == 9:
                return opp_bs if _streak_len() >= 3 else last_bs
            if bid == 10:
                return opp_bs if _streak_len() >= 4 else last_bs
            if bid == 11:
                w = bs_seq[-10:]
                br = w.count("B") / max(1, len(w))
                return "S" if br >= 0.70 else ("B" if br <= 0.30 else opp_bs)
            if bid == 12:
                w = bs_seq[-20:]
                br = w.count("B") / max(1, len(w))
                return "S" if br >= 0.65 else ("B" if br <= 0.35 else last_bs)
            if bid == 13:
                return opp_bs
            if bid == 14:
                if n >= 3 and bs_seq[-2] == bs_seq[-3] and bs_seq[-1] != bs_seq[-2]:
                    return last_bs
                return opp_bs
            if bid == 15:
                if n >= 3:
                    pat = bs_seq[-2:]
                    cb = cs = 0
                    for i in range(n - 2):
                        if bs_seq[i : i + 2] == pat:
                            if bs_seq[i + 2] == "B":
                                cb += 1
                            else:
                                cs += 1
                    if cb != cs:
                        return "B" if cb > cs else "S"
                return opp_bs
            if bid == 16:
                if n >= 4:
                    pat = bs_seq[-3:]
                    cb = cs = 0
                    for i in range(n - 3):
                        if bs_seq[i : i + 3] == pat:
                            if bs_seq[i + 3] == "B":
                                cb += 1
                            else:
                                cs += 1
                    if cb != cs:
                        return "B" if cb > cs else "S"
                return last_bs
            if bid == 17:
                if n >= 5:
                    pat = bs_seq[-4:]
                    cb = cs = 0
                    for i in range(n - 4):
                        if bs_seq[i : i + 4] == pat:
                            if bs_seq[i + 4] == "B":
                                cb += 1
                            else:
                                cs += 1
                    if cb != cs:
                        return "B" if cb > cs else "S"
                return opp_bs
            if bid == 18:
                if n >= 6:
                    half = bs_seq[-3:]
                    mirrored = ["S" if x == "B" else "B" for x in reversed(half)]
                    return mirrored[0]
                return opp_bs
            if bid == 19:
                if len(seq) >= 2:
                    ld = seq[-1]
                    cb = cs = 0
                    for i in range(len(seq) - 1):
                        if seq[i] == ld:
                            if seq[i + 1] >= 5:
                                cb += 1
                            else:
                                cs += 1
                    if cb != cs:
                        return "B" if cb > cs else "S"
                return last_bs
            if bid == 20:
                return "B" if (sum(seq[-3:]) % 2 == 0) else "S"
            if bid == 21:
                w = seq[-5:]
                return "S" if (sum(w) / max(1, len(w))) >= 4.5 else "B"
            if bid == 22:
                primes = {2, 3, 5, 7}
                w = seq[-8:]
                p_cnt = sum(1 for d in w if d in primes)
                return "B" if p_cnt >= (len(w) - p_cnt) else "S"
            if bid == 23:
                ld = seq[-1] if seq else 5
                if ld in (0, 1):
                    return "B"
                if ld in (8, 9):
                    return "S"
                return opp_bs
            if bid == 24:
                w = seq[-6:]
                odd_big = sum(1 for d in w if d >= 5 and d % 2 == 1)
                even_small = sum(1 for d in w if d < 5 and d % 2 == 0)
                return "S" if odd_big >= even_small else "B"
            if bid == 25:
                w = bs_seq[-12:]
                sb = sum((0.9 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "B")
                ss = sum((0.9 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "S")
                return "S" if sb > ss + 0.6 else ("B" if ss > sb + 0.6 else opp_bs)
            if bid == 26:
                acc = 0.0
                for i, d in enumerate(seq[-15:]):
                    acc = math.tanh(0.65 * acc + ((d - 4.5) / 4.5) * (0.8 + 0.1 * (i % 5)))
                return "B" if acc >= 0 else "S"
            if bid == 27:
                w = bs_seq[-20:]
                p_b = (w.count("B") + 2) / (len(w) + 4)
                return "S" if p_b >= 0.56 else ("B" if p_b <= 0.44 else last_bs)
            if bid == 28:
                w = bs_seq[-10:]
                p = w.count("B") / max(1, len(w))
                ent = -(p * math.log2(p) + (1 - p) * math.log2(1 - p)) if 0 < p < 1 else 0.0
                return last_bs if ent < 0.72 else opp_bs
            # bid == 29
            w = [1.0 if x == "B" else -1.0 for x in bs_seq[-20:]]
            mean = sum(w) / max(1, len(w))
            var = sum((x - mean) ** 2 for x in w) / max(1, len(w))
            std = math.sqrt(var) if var > 0 else 1.0
            z = mean / std
            if z >= 0.85:
                return "S"
            if z <= -0.85:
                return "B"
            return opp_bs

        if kind == "formula":
            window = int(spec["window"])
            digits = seq[-window:] or [0]
            sides = bs_seq[-window:] or ["S"]
            fid = int(spec["formula_id"])
            f_id = int(spec["feature_id"])
            d_id = int(spec["decision_id"])
            threshold = float(spec["threshold"])
            coefficient = float(spec["coefficient"])
            modulus = int(spec["modulus"])
            tie_mode = int(spec["tie_mode"])
            bias = float(spec["bias"])
            vals = [1.0 if x == "B" else -1.0 for x in sides]
            mean = sum(vals) / len(vals)
            digit_mean = sum(digits) / len(digits)
            transitions = sum(1 for i in range(1, len(sides)) if sides[i] != sides[i - 1])
            runs = 1
            for j in range(len(sides) - 1, 0, -1):
                if sides[j] == sides[j - 1]: runs += 1
                else: break
            primes = {2, 3, 5, 7}
            features = [
                mean,
                ((sum(digits) % 19) - 9) / 9.0,
                ((math.prod((d + 1) for d in digits[-6:]) % 97) - 48) / 48.0,
                (max(digits) - min(digits)) / 9.0 - 0.5,
                (sum(d % 2 for d in digits) / len(digits)) * 2.0 - 1.0,
                (sum(d in primes for d in digits) / len(digits)) * 2.0 - 1.0,
                (sum(d >= 5 for d in digits) / len(digits)) * 2.0 - 1.0,
                (sum(digits[i] - digits[i - 1] for i in range(1, len(digits))) / max(1, len(digits) - 1)) / 9.0,
                (transitions / max(1, len(sides) - 1)) * 2.0 - 1.0,
                (runs / len(sides)) * 2.0 - 1.0,
                (sum((coefficient ** (len(digits)-1-i))*d for i,d in enumerate(digits)) /
                 max(0.001, sum(coefficient ** (len(digits)-1-i) for i in range(len(digits)))) - 4.5) / 4.5,
                sum((coefficient ** (len(vals)-1-i))*v for i,v in enumerate(vals)) /
                max(0.001, sum(coefficient ** (len(vals)-1-i) for i in range(len(vals)))),
                (sum(vals[i] * vals[i-1] for i in range(1, len(vals))) / max(1, len(vals)-1)),
                ((sides.count("B") / len(sides)) - (sum(1 for i in range(1,len(sides)) if sides[i-1:i+1] == ["S","B"]) / max(1,len(sides)-1))) * 2.0,
                (((sum(digits) + fid) % modulus) / max(1, modulus-1)) * 2.0 - 1.0,
                (-(lambda q: q*math.log2(q) + (1-q)*math.log2(1-q) if 0 < q < 1 else 0.0)(sides.count("B")/len(sides))) + 0.5,
            ]
            x = features[f_id] + bias
            # A bounded nonlinear transform differentiates formula families.
            if d_id == 0: score = x - threshold
            elif d_id == 1: score = x + threshold
            elif d_id == 2: score = -x + bias
            elif d_id == 3: score = x * coefficient
            elif d_id == 4: score = (int(round((x + 1) * 100)) % modulus) - modulus / 2
            elif d_id == 5: score = ((int(abs(x) * 1000) + fid) % modulus) - modulus / 2
            elif d_id == 6: score = x * x * (1 if x >= 0 else -1) - threshold
            elif d_id == 7: score = -x if fid % 2 else x
            elif d_id == 8: score = x if abs(x) >= threshold else (1.0 if last_bs == "B" else -1.0)
            elif d_id == 9: score = x if abs(x) >= threshold else (-1.0 if last_bs == "B" else 1.0)
            elif d_id == 10: score = (1.0 if x >= threshold else (-1.0 if x <= -threshold else bias))
            else: score = math.sin((x + bias) * (1.0 + (fid % 13)))
            if abs(score) < 1e-12:
                if tie_mode == 0: return last_bs
                if tie_mode == 1: return opp_bs
                if tie_mode == 2: return "B" if (agent_id + n) % 2 == 0 else "S"
                return "S" if (sum(digits) + fid) % 2 == 0 else "B"
            return "B" if score > 0 else "S"

        fam = str(spec["fam"])
        w1 = int(spec["w1"])
        w2 = int(spec["w2"])
        k_len = int(spec["k"])
        thr = float(spec["thr"])
        decay = float(spec["decay"])
        tie = int(spec["tie"])
        mod_div = int(spec.get("mod_div", 2))
        if tie == 0:
            fallback = last_bs
        elif tie == 1:
            fallback = opp_bs
        elif tie == 2:
            fallback = "B" if (agent_id + n) % 2 == 0 else "S"
        elif tie == 3:
            fallback = "S" if (agent_id + n) % 2 == 0 else "B"
        elif tie == 4:
            fallback = "B" if (sum(seq[-3:]) % mod_div) < (mod_div / 2.0) else "S"
        else:
            fallback = "S" if (sum(seq[-3:]) % mod_div) < (mod_div / 2.0) else "B"

        if fam == "streak_follow":
            return last_bs if _streak_len() >= k_len else fallback
        if fam == "streak_break":
            return opp_bs if _streak_len() >= k_len else fallback
        if fam == "maj_trend":
            win_slice = bs_seq[-w2:]
            br = win_slice.count("B") / max(1, len(win_slice))
            if br >= thr:
                return "B"
            if br <= (1.0 - thr):
                return "S"
            return fallback
        if fam == "maj_rev":
            win_slice = bs_seq[-w2:]
            br = win_slice.count("B") / max(1, len(win_slice))
            if br >= thr:
                return "S"
            if br <= (1.0 - thr):
                return "B"
            return fallback
        if fam == "exp_decay":
            win_slice = bs_seq[-w1:]
            sb = sum((decay ** (len(win_slice) - 1 - i)) for i, x in enumerate(win_slice) if x == "B")
            ss = sum((decay ** (len(win_slice) - 1 - i)) for i, x in enumerate(win_slice) if x == "S")
            if abs(sb - ss) < 0.05:
                return fallback
            return "B" if sb > ss else "S"
        if fam == "ngram_match":
            scope = bs_seq[-max(k_len + 2, w2):]
            m_len = len(scope)
            if m_len > k_len:
                pat = scope[-k_len:]
                cb = cs = 0
                for i in range(m_len - k_len):
                    if scope[i : i + k_len] == pat:
                        if scope[i + k_len] == "B":
                            cb += 1
                        else:
                            cs += 1
                if cb != cs:
                    return "B" if cb > cs else "S"
            return fallback
        if fam == "digit_sum":
            d_slice = seq[-w1:] if seq else [0]
            return "B" if ((sum(d_slice) + agent_id + k_len) % mod_div) < (mod_div / 2.0) else "S"
        if fam == "digit_avg":
            d_slice = seq[-w1:] if seq else [4]
            w_sum = sum((decay ** (len(d_slice) - 1 - i)) * d for i, d in enumerate(d_slice))
            w_tot = sum((decay ** (len(d_slice) - 1 - i)) for i in range(len(d_slice)))
            avg = w_sum / max(0.001, w_tot)
            return "S" if avg >= 4.5 else "B"
        if fam == "odd_even_mix":
            d_slice = seq[-w2:] if seq else [0]
            odd_cnt = sum(1 for d in d_slice if d % 2 == 1)
            even_cnt = len(d_slice) - odd_cnt
            if odd_cnt == even_cnt:
                return fallback
            return "B" if odd_cnt > even_cnt else "S"
        if fam == "zscore_band":
            win_slice = [1.0 if x == "B" else -1.0 for x in bs_seq[-w2:]]
            mean = sum(win_slice) / max(1, len(win_slice))
            var = sum((x - mean) ** 2 for x in win_slice) / max(1, len(win_slice))
            std = math.sqrt(var) if var > 0 else 1.0
            z = mean / std
            z_cut = max(0.35, (thr - 0.5) * 4.0)
            if z >= z_cut:
                return "S"
            if z <= -z_cut:
                return "B"
            return fallback
        if fam == "entropy_switch":
            win_slice = bs_seq[-w1:]
            p = win_slice.count("B") / max(1, len(win_slice))
            ent = -(p * math.log2(p) + (1 - p) * math.log2(1 - p)) if 0 < p < 1 else 0.0
            return last_bs if ent < thr else opp_bs
        # es_reservoir
        acc = 0.0
        for i, d in enumerate(seq[-w1:]):
            acc = math.tanh(decay * acc + ((d - 4.5) / 4.5) * (0.75 + 0.05 * ((i + k_len) % 6)))
        if abs(acc) < 0.02:
            return fallback
        return "B" if acc >= 0 else "S"

    def compute_all_agent_predictions(self, items: List[Dict[str, Any]]) -> Dict[int, str]:
        seq, bs_seq = self._extract_ordered_seq(items)
        preds: Dict[int, str] = {}
        for aid in range(1, META_AGENT_ID):
            preds[aid] = self._predict_single_agent(aid, seq, bs_seq, "B")

        ranked = sorted(
            self.agents[: META_AGENT_ID - 1],
            key=lambda a: (a.win_rate_pct(), a.total_wins - a.total_losses),
            reverse=True,
        )
        top5 = ranked[:5]
        vb_votes = sum(1 for a in top5 if preds.get(a.agent_id) == "B")
        meta_side = "B" if vb_votes >= 3 else "S"
        preds[META_AGENT_ID] = meta_side
        return preds

    def predict_side(self, items: List[Dict[str, Any]]) -> Tuple[str, int, int, int, int]:
        if not isinstance(items, list) or not items:
            return "B", 55, 55, 55, 65

        preds = self.compute_all_agent_predictions(items)
        active_ag = self.get_agent(self.sniper_agent_id)
        if self.sniper_active and active_ag is not None:
            side = preds.get(active_ag.agent_id, "B")
        else:
            side = preds.get(META_AGENT_ID, "B")

        tot = float(TOTAL_AGENTS_COUNT)
        agent_votes = [preds[aid] for aid in range(1, TOTAL_AGENTS_COUNT + 1)]
        b_cnt = sum(1 for v in agent_votes if v == "B")
        s_cnt = TOTAL_AGENTS_COUNT - b_cnt
        maj = max(b_cnt, s_cnt)
        wr = int(max(55, min(88, round(50 + (maj / tot) * 35))))
        ctwf = int(max(55, min(90, round((b_cnt / tot) * 100 if side == "B" else (s_cnt / tot) * 100))))
        ctwd = int(max(55, min(90, round(55 + (abs(b_cnt - s_cnt) / tot) * 30))))
        esn = int(max(60, min(92, round(58 + (maj / tot) * 32))))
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
    blk_cnt_btn = f"Blocks: {state.real_block_count}"
    dir_btn = f"Sig: {state.bet_direction}"
    flip_btn = "Flip2B: ON" if state.auto_flip_2blocks else "Flip2B: OFF"
    b0_btn = "B0: ON" if state.b0_gate_on else "B0: OFF"
    tgt_btn = "Target: OFF" if state.target_balance is None else f"Target: {state.target_balance:,.0f}"
    split_btn = "Split: ON" if state.split_active else "Split: OFF"
    return ReplyKeyboardMarkup(
        [
            [trx_btn, wingo_btn, src_btn, blk_cnt_btn, "Agents", "Info"],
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
    state.block_steps = _compute_block_steps_from_balance(bal, state.real_block_count)
    state.last_rebalance_balance = bal
    lines = [f"Bal: {bal:,.2f} (10% Next: {bal * 1.10:,.2f} | REAL Blocks: {state.real_block_count})"]
    if state.split_active and state.reserved_balance > 0:
        lines.append(f"Reserved (50%): {state.reserved_balance:,.2f}")
    for idx, row in enumerate(state.block_steps):
        lines.append(f"B{idx + 1}: {row[0]:,} / {row[1]:,} / {row[2]:,}")
    return "\n".join(lines)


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


def _format_agents_summary() -> str:
    sniper_ag = state.get_agent(state.sniper_agent_id)
    if state.sniper_active and sniper_ag is not None:
        sniper_txt = (
            f"{E_TARGET} Active Sniper: {sniper_ag.code} ({sniper_ag.name}) | "
            f"Virtual vB{sniper_ag.block_index + 1}/L{sniper_ag.level} -> REAL R:B{state.block_index + 1}/L{state.active_bet_level()} "
            f"(5W: {state.block_wins_count}/5" +
            (f" | Recovery: {state.signal_win_streak}/3)" if state.waiting_for_5_wins else ")")
        )
    else:
        sniper_txt = f"{E_WAIT} Waiting for any eligible Agent at vB10+ -> REAL B1..."

    vb10_plus = [a for a in state.agents if a.block_index >= SNIPER_TRIGGER_VBLOCK_INDEX]
    if vb10_plus:
        vb10_line = ", ".join(f"{a.code}(vB{a.block_index + 1}/L{a.level})" for a in vb10_plus[:8])
    else:
        vb10_line = "None yet"

    top_agents = sorted(
        state.agents,
        key=lambda a: (a.block_index, a.level, a.win_rate_pct()),
        reverse=True,
    )[:8]
    rows = [
        f"{a.code}: vB{a.block_index + 1} L{a.level} (WR {a.win_rate_pct()}%)"
        for a in top_agents
    ]
    return (
        f"{E_ROBOT} 2,000 Unique Strategy Agents (Uncapped Virtual vB1+ | Sniper@vB10->R:B1 | REAL Blocks: {state.real_block_count})\n"
        f"{sniper_txt}\n"
        f"{E_PIN} vB10+ Agents: {vb10_line}\n\n"
        f"{E_INFO} Top 8 by Virtual Block/Level:\n" + "\n".join(f"• {r}" for r in rows)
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
        sniper_ag = state.get_agent(state.sniper_agent_id)
        ag_tag = (
            f"Sniper:{sniper_ag.code}(vB{sniper_ag.block_index + 1}->R:B{state.block_index + 1})"
            if (state.sniper_active and sniper_ag)
            else "Sniper:Wait-vB10"
        )
        game_label = f"WINGO 30S (2,000 Agents vB1+ | {ag_tag} | R-Blocks:{state.real_block_count})"
    bal_val = state.active_balance()
    tgt_str = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
    dir_label = "FOLLOW (အတည့်)" if state.bet_direction == "FOLLOW" else "REVERSE (ပြောင်းပြန်)"
    flip_cfg = "ON" if state.auto_flip_2blocks else "OFF"
    b0_cfg = "ON" if state.b0_gate_on else "OFF"
    active_lvl = state.active_bet_level()

    tot_games = state.wins + state.losses
    wr = int(round((state.wins / tot_games) * 100)) if tot_games > 0 else 62

    if state.waiting_for_5_wins:
        wait_target = 3 if (state.active_game == "WINGO" and state.mode == "REAL" and state.sniper_active) else REQUIRED_WINS_TO_ADVANCE_OR_RESET
        status_line = f"{E_WAIT} Recovery Wins: {state.signal_win_streak}/{wait_target} -> Next Block\n"
    elif state.mode == "REAL" and state.b0_gate_on and not state.block_armed_by_loss:
        status_line = f"{E_WAIT} B0 (Wait loss to L{state.level_max} -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1)\n"
    elif state.active_game == "WINGO" and state.mode == "REAL" and not state.sniper_active:
        status_line = f"{E_WAIT} Sniper: Waiting for any eligible Agent at vB10+ -> Start REAL B1 with its current Level/Win Count\n"
    else:
        sniper_ag = state.get_agent(state.sniper_agent_id)
        vb_cur = f"vB{sniper_ag.block_index + 1}" if sniper_ag else "vB10+"
        status_line = f"{E_PIN} R:B{state.block_index + 1} / {vb_cur} Wins to Reset: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"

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

    block_lines: List[str] = []
    for idx, row in enumerate(state.block_steps):
        mark = f" {E_WIN} (Active)" if state.block_index == idx else ""
        block_lines.append(f"{E_BRICK} B{idx + 1}: {row[0]:,} / {row[1]:,} / {row[2]:,}{mark}")

    return (
        f"{E_INFO} INFO (2,000 Agents vB1+ | Sniper@vB10->R:B1 | REAL {state.real_block_count} Blocks)\n"
        f"{E_GAME} Game: {game_label} | {E_ROBOT} {mode_str} | {E_SIGNAL} Sig: {sig_str}\n"
        f"{E_CHART} WR: {wr}% | {E_PIN} BetL{active_lvl} (SigL{state.current_level}) | Range: {state.range_label} | R:B{state.block_index + 1}\n"
        f"{E_TARGET} Bet Mode: {dir_label}\n"
        f"{lost_blk_line}"
        f"{status_line}"
        f"{split_line}"
        f"{E_MONEY} Bal: {bal_val:,.2f} | {E_CASH} P/L: {state.net_pnl:+.2f} | {E_TARGET} TgtBal: {tgt_str}\n\n"
        + "\n".join(block_lines)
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
    state.current_level = 1
    state.rev_level = 1
    return f" | Direction flipped: {old_dir} -> {new_dir}"


def _sync_sniper_agent_vb_to_real_block() -> None:
    """
    When active sniper is running in REAL mode, maps REAL block_index (0 => R:B1, 1 => R:B2...)
    directly to sniper agent's virtual block_index (9 => vB10, 10 => vB11, 11 => vB12...).
    """
    if not state.sniper_active or state.sniper_agent_id is None:
        return
    ag = state.get_agent(state.sniper_agent_id)
    if ag is None:
        return
    target_vb_idx = SNIPER_TRIGGER_VBLOCK_INDEX + max(0, state.block_index)
    if ag.block_index < target_vb_idx:
        ag.block_index = target_vb_idx
        ag.level = 1
        ag.waiting_for_5_wins = False
        ag.win_streak_wait = 0
        ag.pending_block_target = target_vb_idx
    state.sniper_last_vb_idx = ag.block_index


async def _apply_win_progression(app: Application, game_tag: str) -> None:
    if state.waiting_for_5_wins:
        state.signal_win_streak += 1
        if state.signal_win_streak >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
            target_b = min(state.max_real_block_index(), state.pending_block_target_after_5_wins)
            state.block_index = target_b
            state.current_level = 1
            state.rev_level = 1
            state.block_wins_count = 0
            state.waiting_for_5_wins = False
            state.signal_win_streak = 0
            if state.resume_b1_after_5_wins and target_b == 0:
                state.block_armed_by_loss = True
                state.resume_b1_after_5_wins = False
            flip_msg = _maybe_flip_direction_on_next_block()
            state.current_level = 1
            state.rev_level = 1
            _sync_sniper_agent_vb_to_real_block()
            ag = state.get_agent(state.sniper_agent_id)
            vb_note = f" / vB{ag.block_index + 1}" if (state.sniper_active and ag) else ""
            await _send_bet_log(
                app,
                f"{E_WIN} [{game_tag}] {REQUIRED_WINS_TO_ADVANCE_OR_RESET} {state.bet_direction} Wins reached! Advancing to R:B{state.block_index + 1}{vb_note} (5W reset to 0/5, Range {state.range_label}){flip_msg}.",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WAIT} [{game_tag}] {state.bet_direction} Win {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} (Waiting for R:B{state.pending_block_target_after_5_wins + 1}).",
            )


async def _apply_loss_progression(app: Application, game_tag: str, prev_lvl: int) -> None:
    if prev_lvl < state.level_max:
        return

    if state.mode == "REAL" and state.b0_gate_on and not state.block_armed_by_loss:
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.block_wins_count = 0
        state.waiting_for_5_wins = True
        state.signal_win_streak = 0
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

    max_r_idx = state.max_real_block_index()
    if state.block_index >= max_r_idx:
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

        state.reset_sniper_cycle(reset_sniper_agent_to_vb1=True)
        state.waiting_for_5_wins = state.b0_gate_on
        state.resume_b1_after_5_wins = state.b0_gate_on
        state.block_armed_by_loss = not state.b0_gate_on
        details = _apply_rebalance_for_balance(bal)
        await _send_bet_log(
            app,
            f"{E_WARN} [{game_tag}] Max REAL block R:B{max_r_idx + 1} (L{state.level_max}) lost!{flip_note} Resetting Sniper & rebalanced:\n{details}",
        )
        return

    # Advance active block on full range loss:
    # e.g., vB10 / R:B1 lost -> next block is vB11 / R:B2 (and 5 wins on R:B2 / vB11 will reset & wait for next vB10 agent)
    next_r_idx = min(max_r_idx, state.block_index + 1)
    state.block_index = next_r_idx
    state.current_level = 1
    state.rev_level = 1
    state.block_wins_count = 0
    state.waiting_for_5_wins = False
    state.signal_win_streak = 0
    _sync_sniper_agent_vb_to_real_block()
    ag = state.get_agent(state.sniper_agent_id)
    vb_txt = f" / vB{ag.block_index + 1}" if (state.sniper_active and ag) else ""
    await _send_bet_log(
        app,
        f"{E_WARN} [{game_tag}] Range {state.range_label} max (L{state.level_max}) lost!{flip_note} "
        f"Advancing directly to R:B{state.block_index + 1}{vb_txt} (L1) | 5 wins here will reset & wait for next vB10 Agent.",
    )


def _record_block_win_and_check_reset(app_mode: str) -> Tuple[str, bool]:
    """
    Returns (message_note, completed_5_wins_cycle).
    When 5 wins are completed on the active REAL/Virtual block (e.g., REAL B2 / Virtual vB7),
    resets Sniper & virtual agent back to vB1 and waits for the next agent reaching vB10.
    """
    state.block_wins_count += 1
    ag = state.get_agent(state.sniper_agent_id)
    vb_label = f" / vB{ag.block_index + 1}" if (state.sniper_active and ag) else ""
    if state.block_wins_count >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
        done_b = state.block_index + 1
        state.reset_sniper_cycle(reset_sniper_agent_to_vb1=True)
        if app_mode == "REAL" and state.b0_gate_on:
            state.block_armed_by_loss = False
        return (
            f"\n{E_WIN} {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins on R:B{done_b}{vb_label} completed! "
            f"Resetting & waiting for next Agent reaching vB10 (L1).",
            True,
        )
    return (
        f"\n{E_PIN} R:B{state.block_index + 1}{vb_label} Win progress: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}",
        False,
    )


def _update_virtual_agents_on_result(latest_issue: str, latest_bs: str) -> List[VirtualAgentState]:
    """Settle every agent's own virtual prediction. Normal wins count only in Range;
    a failed block enters a 3-win recovery where wins at every level count.
    Out-of-range signal results still move the agent's level, but do not count as
    normal block wins or create a money bet.
    """
    newly_at_vb10: List[VirtualAgentState] = []
    for ag in state.agents:
        if not ag.pending_issue or not _issue_matches(ag.pending_issue, latest_issue):
            continue

        p_side = ag.pending_side
        p_lvl = ag.pending_level
        p_in_range = ag.pending_in_range
        was_recovery = ag.waiting_for_5_wins
        ag.pending_issue = ""
        won = (p_side == latest_bs)

        if won:
            ag.total_wins += 1
            ag.level = 1
            if was_recovery:
                # Recovery is deliberately range-independent: any level can add a win.
                ag.win_streak_wait += 1
                if ag.win_streak_wait >= 3:
                    previous_block = ag.block_index
                    ag.block_index = max(ag.block_index + 1, ag.pending_block_target)
                    ag.level = 1
                    ag.wins_in_block = 0
                    ag.waiting_for_5_wins = False
                    ag.win_streak_wait = 0
                    ag.pending_block_target = 0
                    if previous_block < SNIPER_TRIGGER_VBLOCK_INDEX <= ag.block_index:
                        newly_at_vb10.append(ag)
            elif p_in_range:
                ag.wins_in_block += 1
                if ag.wins_in_block >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
                    if ag.block_index >= 2:
                        # Completing 5 wins on an advanced virtual block returns this
                        # agent to vB1; an active REAL follower is released by the sync step.
                        ag.reset_to_vb1()
                    else:
                        ag.wins_in_block = 0
        else:
            ag.total_losses += 1
            if was_recovery:
                # A recovery loss does not erase already accumulated recovery wins.
                # Keep cycling levels so all levels remain eligible for recovery wins.
                ag.level = 1 if p_lvl >= state.level_max else max(1, p_lvl + 1)
            else:
                next_level = p_lvl + 1
                if next_level > state.level_max:
                    # Full normal-range block failure: do not advance immediately.
                    # Wait for 3 wins, including wins outside the configured Range.
                    ag.waiting_for_5_wins = True
                    ag.win_streak_wait = 0
                    ag.pending_block_target = ag.block_index + 1
                    ag.wins_in_block = 0
                    ag.level = 1
                else:
                    ag.level = max(1, next_level)

    return newly_at_vb10


async def _sync_sniper_with_virtual_agents(
    app: Application,
    newly_at_vb10: List[VirtualAgentState],
    short_issue: str,
) -> None:
    """REAL is a follower of one selected virtual agent.
    Selection rebases that agent's current virtual block to REAL B1 and copies
    its exact Level, 5-win progress, and recovery progress. Later block changes
    are mirrored relative to the selection-time virtual block.
    """
    if state.active_game != "WINGO" or state.mode != "REAL":
        return

    ag = state.get_agent(state.sniper_agent_id) if state.sniper_active else None
    if state.sniper_active and (ag is None or ag.block_index == 0):
        released_code = ag.code if ag is not None else "unknown"
        state.sniper_active = False
        state.sniper_agent_id = None
        state.sniper_origin_vb_idx = -1
        state.sniper_last_vb_idx = -1
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.block_wins_count = 0
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.pending_block_target_after_5_wins = 0
        await _send_bet_log(
            app,
            f"{E_INFO} Agent {released_code} returned to Virtual B1 after completing its 5-win cycle. REAL session released; Virtual state preserved.",
        )
        ag = None

    if not state.sniper_active:
        eligible = [a for a in state.agents if a.block_index >= SNIPER_TRIGGER_VBLOCK_INDEX]
        if not eligible:
            return
        chosen = random.choice(eligible)
        state.sniper_active = True
        state.sniper_agent_id = chosen.agent_id
        state.sniper_origin_vb_idx = chosen.block_index
        state.sniper_last_vb_idx = chosen.block_index
        state.block_index = 0  # Selection-time rebase: any vB10+ starts at REAL B1.
        state.current_level = chosen.level
        state.rev_level = chosen.level
        state.block_wins_count = chosen.wins_in_block
        state.waiting_for_5_wins = chosen.waiting_for_5_wins
        state.signal_win_streak = chosen.win_streak_wait
        state.pending_block_target_after_5_wins = 0
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
        recovery_note = f" | Recovery: {chosen.win_streak_wait}/3" if chosen.waiting_for_5_wins else ""
        await _send_bet_log(
            app,
            f"{E_ALERT} SNIPER SELECTED [{chosen.code} — {chosen.name}] at {short_issue}!\n"
            f"• Virtual: vB{chosen.block_index + 1} L{chosen.level} | Win: {chosen.wins_in_block}/5 | WR: {chosen.win_rate_pct()}%{recovery_note}\n"
            f"• REAL Action: Start R:B1 L{chosen.level} | Win: {chosen.wins_in_block}/5",
        )
        await _send_signal_channel(
            app,
            f"{E_ALERT} SNIPER READY [{chosen.code} — {chosen.name}]\n"
            f"• Virtual: vB{chosen.block_index + 1} L{chosen.level} | Win: {chosen.wins_in_block}/5\n"
            f"• REAL Action: R:B1 L{chosen.level}",
        )
        return

    ag = state.get_agent(state.sniper_agent_id)
    if ag is None:
        state.reset_sniper_cycle(reset_sniper_agent_to_vb1=False)
        return

    # The selected agent's current level and progress are authoritative.
    relative_block = max(0, ag.block_index - state.sniper_origin_vb_idx)
    mapped_real_block = min(state.max_real_block_index(), relative_block)
    changed_block = mapped_real_block != state.block_index
    state.block_index = mapped_real_block
    state.current_level = ag.level
    state.rev_level = ag.level
    state.block_wins_count = ag.wins_in_block
    state.waiting_for_5_wins = ag.waiting_for_5_wins
    state.signal_win_streak = ag.win_streak_wait
    state.sniper_last_vb_idx = ag.block_index

    if changed_block:
        await _send_bet_log(
            app,
            f"{E_INFO} REAL follows {ag.code}: Virtual vB{ag.block_index + 1} -> R:B{state.block_index + 1}, L{ag.level}, Win {ag.wins_in_block}/5" +
            (f", Recovery {ag.win_streak_wait}/3" if ag.waiting_for_5_wins else ""),
        )


async def _settle_pending_if_resolved(app: Application, latest_issue: str, latest_bs: str) -> None:
    short_issue = latest_issue[-3:]
    newly_at_vb10 = _update_virtual_agents_on_result(latest_issue, latest_bs)

    sig_pending = state.pending_signal
    sig_won: Optional[bool] = None
    if sig_pending:
        p_issue = str(sig_pending.get("issue", ""))
        if _issue_matches(p_issue, latest_issue):
            state.pending_signal = None
            sig_side = str(sig_pending.get("side", "B")).upper()
            sig_lvl = int(sig_pending.get("level", 1))
            sig_ag_code = str(sig_pending.get("agent_code", f"A{META_AGENT_ID:03d}"))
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
                await _send_signal_channel(
                    app,
                    f"{E_WIN} WIN \u2022 {short_issue} (Result: {latest_bs}) | {sig_ag_code} ({tag}) | R:B{state.block_index + 1} Wins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} {E_CELEB}",
                )
            else:
                await _send_signal_channel(
                    app,
                    f"{E_LOSS} LOSS \u2022 {short_issue} (Result: {latest_bs}) | {sig_ag_code} ({tag}) | R:B{state.block_index + 1} Wins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}",
                )

            # Standalone VIRTUAL mode keeps its existing global progression.
            # REAL WINGO progression is synchronized from the selected agent below.
            if state.mode != "REAL":
                dir_won = rev_won if state.bet_direction == "REVERSE" else sig_won
                dir_prev_lvl = prev_rev_lvl if state.bet_direction == "REVERSE" else sig_lvl
                if dir_won:
                    await _apply_win_progression(app, "WINGO 30S")
                else:
                    await _apply_loss_progression(app, "WINGO 30S", dir_prev_lvl)

    pending = state.pending_bet
    completed_5w_reset = False
    if pending:
        p_bet_issue = str(pending.get("issue", ""))
        if _issue_matches(p_bet_issue, latest_issue):
            state.pending_bet = None
            side = str(pending["side"]).upper()
            amt = float(pending["amount"])
            mode = pending["mode"]
            bet_dir = str(pending.get("direction", "FOLLOW")).upper()
            bet_lvl = int(pending.get("level", 1))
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

                if not (mode == "REAL" and state.active_game == "WINGO"):
                    extra_note, completed_5w_reset = _record_block_win_and_check_reset(mode)
                else:
                    extra_note = ""  # REAL progress is reported by the virtual-agent sync event.

                await _send_bet_log(
                    app,
                    f"{E_WIN} WIN [WINGO 30S | {mode} | {bet_dir}] \u2022 {short_issue} (Result: {latest_bs}) | +{payout:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}{extra_note}",
                )
            else:
                state.net_pnl = round(state.net_pnl - amt, 2)
                state.losses += 1
                lvl_note = ""
                if bet_lvl >= state.level_max:
                    if mode == "REAL" and state.active_game == "WINGO":
                        lvl_note = f"\n{E_WARN} Virtual block failed -> Recovery: 3 Wins (all Levels)."
                    else:
                        state.block_wins_count = 0
                        lvl_note = f"\n{E_WARN} Full block (up to L{state.level_max}) lost -> 5W count reset to 0/5."
                await _send_bet_log(
                    app,
                    f"{E_LOSS} LOSS [WINGO 30S | {mode} | {bet_dir}] \u2022 {short_issue} (Result: {latest_bs}) | -{amt:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}{lvl_note}",
                )

    if not completed_5w_reset:
        await _sync_sniper_with_virtual_agents(app, newly_at_vb10, short_issue)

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

    next_issue = str(int(latest_issue) + 1) if latest_issue.isdigit() else latest_issue
    short_next = next_issue[-3:]

    agent_preds = state.compute_all_agent_predictions(items)
    for ag in state.agents:
        p_side = agent_preds.get(ag.agent_id, "B")
        # In REAL mode the virtual agent's evaluated side includes the global
        # FOLLOW/REVERSE setting, so the actual REAL bet has the same outcome.
        if state.mode == "REAL":
            p_side = state.resolve_bet_side(p_side)
        in_rng = (not ag.waiting_for_5_wins) and (state.level_min <= ag.level <= state.level_max)
        ag.pending_issue = next_issue
        ag.pending_side = p_side
        ag.pending_level = ag.level
        ag.pending_in_range = in_rng

    sniper_ag = state.get_agent(state.sniper_agent_id)
    if state.mode == "REAL" and state.sniper_active and sniper_ag is not None:
        side = state.resolve_bet_side(agent_preds.get(sniper_ag.agent_id, "B"))
        ag_code = sniper_ag.code
        vb_tag = f"vB{sniper_ag.block_index + 1}"
    else:
        side, _, _, _, _ = state.predict_side(items)
        ag_code = sniper_ag.code if sniper_ag else f"A{META_AGENT_ID:03d}"
        vb_tag = f"vB{sniper_ag.block_index + 1}" if sniper_ag else "Meta"

    is_real_sniper = state.mode == "REAL" and state.active_game == "WINGO" and state.sniper_active and sniper_ag is not None
    if is_real_sniper:
        # A REAL follower must settle exactly like its selected virtual agent.
        bet_side = side
        state.current_level = sniper_ag.level
        state.rev_level = sniper_ag.level
        bet_lvl = sniper_ag.level
    else:
        bet_side = state.resolve_bet_side(side)
        bet_lvl = state.active_bet_level()
    side_word = "BIG" if bet_side == "B" else "SMALL"

    sig_lvl = sniper_ag.level if is_real_sniper else state.current_level
    blk = state.block_index + 1

    if next_issue != state.last_sent_signal_issue:
        state.last_sent_signal_issue = next_issue
        state.pending_signal = {
            "issue": next_issue,
            "side": (bet_side if is_real_sniper else side),
            "level": sig_lvl,
            "agent_code": ag_code,
        }
        if state.signal_on:
            await _send_signal_channel(
                app,
                f"{E_TARGET} {short_next} \u2014 {side_word} (L{sig_lvl}) | Agent: {ag_code} [{vb_tag} \u2192 R:B{blk}]",
            )

    if await _check_and_stop_if_target_reached(app, "WINGO 30S"):
        return

    if not state.auto_bet_on:
        print(f"[WINGO_SKIP_BET] next={short_next} auto_bet_on=False", flush=True)
        return

    if state.mode == "REAL" and not state.sniper_active:
        print(f"[WINGO_WAIT_SNIPER] next={short_next} waiting for agent reaching vB10", flush=True)
        return

    if not state.can_place_block_bet():
        print(f"[WINGO_SKIP_B0] next={short_next} waiting loss/5-wins to B1", flush=True)
        return

    # Recovery rounds are VIRTUAL-only observation rounds. The selected agent
    # continues collecting its cumulative 3 recovery wins, but REAL must not
    # place a bet, calculate/use a stake, or create a pending REAL bet.
    recovery_wait = bool(is_real_sniper and sniper_ag.waiting_for_5_wins)
    if recovery_wait or state.waiting_for_5_wins:
        progress = sniper_ag.win_streak_wait if recovery_wait else state.signal_win_streak
        print(
            f"[WINGO_SKIP_BET] next={short_next} recovery_wait=True progress={progress}/3",
            flush=True,
        )
        if recovery_wait:
            await _send_bet_log(
                app,
                f"{E_WAIT} [WINGO 30S | REAL | {state.bet_direction}] • {short_next} — "
                f"Recovery {progress}/3 (Virtual only; REAL Bet OFF until next Block).",
            )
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
                f"{E_TARGET} BET [WINGO 30S | REAL | {state.bet_direction} | {ag_code} {vb_tag}] \u2022 {short_next} \u2014 {side_word} (L{bet_lvl} | Range {state.range_label})\n"
                f"{E_MONEY} Amount: {amt:,} | R:B{blk} (5W: {state.block_wins_count}/5)",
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


# --- TRX Direct Bet ---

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

        extra_note, _ = _record_block_win_and_check_reset(mode)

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
    print("[TRX] Direct bet dispatcher ready.", flush=True)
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
                    return

                if _is_trx_waiting_message(txt):
                    if state.trx_has_active_signal:
                        state.trx_has_active_signal = False
                        state.trx_loss_queue.put_nowait(time.time())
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


async def _toggle_real_block_count(update: Update, target_blocks: Optional[int] = None) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()

    if target_blocks in (3, 4):
        state.real_block_count = target_blocks
    else:
        state.real_block_count = 3 if state.real_block_count == 4 else 4

    state.block_steps = _compute_block_steps_from_balance(state.active_balance(), state.real_block_count)
    if state.block_index > state.max_real_block_index():
        state.block_index = state.max_real_block_index()

    div_note = "÷49 (1+2+4 blocks)" if state.real_block_count == 3 else "÷105 (1+2+4+8 blocks)"
    if update.message:
        await update.message.reply_text(
            f"{E_BRICK} REAL Block Split set to {state.real_block_count} Blocks ({div_note}).\n"
            f"Virtual Agents run uncapped vB1+ (Sniper triggers at vB10 -> R:B1).",
            reply_markup=_reply_keyboard(),
        )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"{E_ROBOT} Bot Ready (WINGO 2,000 Agents vB1+ / Sniper@vB10->R:B1 / TRX Direct Bet).",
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


async def cmd_agents(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    if update.message:
        await update.message.reply_text(_format_agents_summary(), reply_markup=_reply_keyboard())


async def cmd_real(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.mode = "REAL"
    state.block_armed_by_loss = not state.b0_gate_on
    state.reset_sniper_cycle(reset_sniper_agent_to_vb1=False)
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"Switched to REAL mode ({state.real_block_count} REAL Blocks | Sniper waits for Agent reaching vB10 -> R:B1).",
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
        status_txt = "ON"
    else:
        state.block_armed_by_loss = True
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.resume_b1_after_5_wins = False
        status_txt = "OFF"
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
    state.reset_sniper_cycle(reset_sniper_agent_to_vb1=False)
    if state.mode == "REAL":
        state.block_armed_by_loss = not state.b0_gate_on
    state.resume_b1_after_5_wins = False
    if state.active_game == "TRX":
        state.reset_trx_cycle(require_initial_win=True)
    if update.message:
        extra = ""
        if state.active_game == "WINGO" and state.mode == "REAL":
            extra = " | Sniper selects any vB10+ agent -> R:B1 with copied Level/Win Count"
        elif state.active_game == "TRX":
            extra = " | Waiting for 1st WIN"
        await update.message.reply_text(
            f"{E_WIN} Auto-Bet STARTED ({state.active_game} | {state.mode} | Blocks:{state.real_block_count} | Range {state.range_label}){extra}.",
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
                    f"{E_TARGET} Target Balance set to {state.target_balance:,.2f}.",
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
    elif low.startswith("blocks"):
        await _toggle_real_block_count(update, None)
    elif low == "agents":
        await cmd_agents(update, context)
    elif low.startswith("sigsrc") or low in ("mistake", "pioneer", "pioneer plus"):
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
        await _toggle_auto_flip_2blocks(update, None)
    elif low.startswith("b0") or low in ("block0", "block 0", "b0 on", "b0 off"):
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
            f"Range updated: {state.range_label} (Bet on L{l_min}-L{l_max})",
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
        for ag in state.agents:
            ag.reset_to_vb1()
            ag.total_wins = 0
            ag.total_losses = 0
            ag.pending_issue = ""
        state.reset_sniper_cycle(reset_sniper_agent_to_vb1=False)
        state.block_steps = _compute_block_steps_from_balance(state.active_balance(), state.real_block_count)
        state.resume_b1_after_5_wins = False
        state.block_armed_by_loss = not state.b0_gate_on
        state.reserved_balance = 0.0
        state.split_active = False
        state.net_pnl = 0.0
        state.wins = 0
        state.losses = 0
        state.reset_trx_cycle(require_initial_win=True)
        state.last_rebalance_balance = state.active_balance()
        await update.message.reply_text(f"All {TOTAL_AGENTS_COUNT} agents & REAL state reset.", reply_markup=_reply_keyboard())
    elif low.startswith("target"):
        state.awaiting_target_amount = True
        cur_t = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
        await update.message.reply_text(
            f"{E_TARGET} Current Target Balance: {cur_t}\nEnter target balance amount (Example: 70000) or 'off' to disable:",
            reply_markup=_reply_keyboard(),
        )
    elif low.startswith("wingo"):
        state.active_game = "WINGO"
        await update.message.reply_text(f"Active game: WINGO 30S ({TOTAL_AGENTS_COUNT} Agents | Sniper@vB10->R:B1 | TRX paused)", reply_markup=_reply_keyboard())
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

    if data == "cmd_info":
        await query.message.reply_text(_format_info_text())
    elif data == "cmd_agents":
        await query.message.reply_text(_format_agents_summary())
    elif data == "cmd_toggle_signal":
        state.signal_on = not state.signal_on
        await query.message.reply_text(f"Signal: {'ON' if state.signal_on else 'OFF'}")


# --- Web Server ---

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
    app.add_handler(CommandHandler("agents", cmd_agents))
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
                state.block_steps = _compute_block_steps_from_balance(bal_val, state.real_block_count)
                state.last_rebalance_balance = bal_val
        print(f"[BOOT_LOGIN] user={BOT_USERNAME} ok={ok_login} msg={login_msg!r}", flush=True)

    if state.auto_bet_on:
        state.reset_sniper_cycle(reset_sniper_agent_to_vb1=False)
        if state.mode == "REAL":
            state.block_armed_by_loss = not state.b0_gate_on
        if state.active_game == "TRX":
            state.reset_trx_cycle(require_initial_win=True)
        extra = f" | {state.active_trx_source_info()['short']} | Waiting for 1st WIN" if state.active_game == "TRX" else ""
        await _send_bet_log(
            app,
            f"{E_ROBOT} Bot Restarted & Auto-Bet STARTED ({state.active_game} | {state.mode} | Blocks:{state.real_block_count} | Range {state.range_label}){extra}{login_note}",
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
