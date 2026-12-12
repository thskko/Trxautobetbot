import asyncio
import json
import math
import os
import random
import re
import time
import traceback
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

# Block တစ်ခုချင်းစီ၏ Level 3 ခု (1x, 2x, 4x) Martingale
LEVEL_3_MULTS: Tuple[int, int, int] = (1, 2, 4)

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

TOTAL_AGENTS_COUNT = 1000
AGENT_STATE_FILE = os.getenv("AGENT_STATE_FILE", "agent_state.json")
META_AGENT_ID = TOTAL_AGENTS_COUNT  # compatibility only; no meta-vote agent is created
DEFAULT_ENTRY_BLOCK = max(1, int(os.getenv("DEFAULT_ENTRY_BLOCK", "6")))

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
    "A0001 Follow Last-1",
    "A0002 Follow 2-Streak",
    "A0003 Follow 3-Streak",
    "A0004 Maj Last-5",
    "A0005 Maj Last-10",
    "A0006 Weighted Trend-8",
    "A0007 Anti Last-1",
    "A0008 Break 2-Streak",
    "A0009 Break 3-Streak",
    "A0010 Break 4-Streak",
    "A0011 MeanRev 10 (70%)",
    "A0012 MeanRev 20 (65%)",
    "A0013 ZigZag Chop",
    "A0014 Pair BB/SS",
    "A0015 2-Gram Match",
    "A0016 3-Gram Match",
    "A0017 4-Gram Match",
    "A0018 Mirror Sym-6",
    "A0019 LastDigit Markov",
    "A0020 Sum3 Parity",
    "A0021 DigitAvg5 MeanRev",
    "A0022 Prime vs Comp",
    "A0023 Extreme Digit Rebound",
    "A0024 Odd-Big Cross",
    "A0025 CTW Tree",
    "A0026 5D-ESN Reservoir",
    "A0027 Beta-Bayes Post",
    "A0028 Entropy Regime",
    "A0029 Z-Score Dev",
]


def _build_unique_1000_strategies() -> List[Tuple[str, Dict[str, Any]]]:
    strategies: List[Tuple[str, Dict[str, Any]]] = []
    seen_signatures: set[Tuple[Any, ...]] = set()
    seen_labels: set[str] = set()

    for idx in range(1, 30):
        base_name = BASE_29_STRATEGY_NAMES[idx - 1]
        label = base_name.split(" ", 1)[1] if " " in base_name else base_name
        sig = ("base", idx)
        seen_signatures.add(sig)
        full_label = f"A{idx:04d} {label}"
        seen_labels.add(full_label)
        strategies.append((full_label, {"kind": "base", "base_id": idx, "sig": sig}))

    families = [
        "streak_follow",
        "streak_break",
        "maj_trend",
        "maj_rev",
        "exp_decay",
        "ngram_match",
        "digit_sum",
        "digit_avg",
        "odd_even_mix",
        "zscore_band",
        "entropy_switch",
        "es_reservoir",
    ]

    agent_num = 30
    while len(strategies) < TOTAL_AGENTS_COUNT:
        created = False
        for salt in range(0, 5000):
            fam = families[(agent_num * 7 + salt * 13) % len(families)]
            w1 = 2 + ((agent_num * 3 + salt * 5) % 48)
            w2 = 4 + ((agent_num * 11 + salt * 7) % 62)
            k_len = 2 + ((agent_num * 5 + salt * 3) % 6)
            thr_pct = 51 + ((agent_num * 5 + salt * 9) % 36)
            decay = round(0.45 + (((agent_num * 13 + salt * 17) % 53) * 0.01), 2)
            tie_mode = (agent_num * 3 + salt * 7) % 6
            mod_div = 2 + ((agent_num * 2 + salt) % 9)

            sig = (fam, w1, w2, k_len, thr_pct, decay, tie_mode, mod_div)
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)

            short_tag = {
                "streak_follow": f"FStrk-{k_len}@{w1}m{mod_div}t{tie_mode}",
                "streak_break": f"BStrk-{k_len}@{w1}m{mod_div}t{tie_mode}",
                "maj_trend": f"Trend-{w1}/{w2}@{thr_pct}%t{tie_mode}",
                "maj_rev": f"Rev-{w1}/{w2}@{thr_pct}%t{tie_mode}",
                "exp_decay": f"Decay-{w1}@{decay:.2f}t{tie_mode}",
                "ngram_match": f"{k_len}Gram@{w2}t{tie_mode}",
                "digit_sum": f"DSum-{w1}%{k_len}m{mod_div}",
                "digit_avg": f"DAvg-{w1}@{decay:.2f}m{mod_div}",
                "odd_even_mix": f"OE-{w1}/{w2}m{mod_div}t{tie_mode}",
                "zscore_band": f"ZBand-{w2}@{thr_pct}t{tie_mode}",
                "entropy_switch": f"Ent-{w1}@{thr_pct}%t{tie_mode}",
                "es_reservoir": f"ESN-{w1}-{k_len}@{decay:.2f}t{tie_mode}",
            }[fam]

            label_txt = f"A{agent_num:04d} {short_tag}"
            if label_txt in seen_labels:
                label_txt = f"{label_txt}#{salt}"
            seen_labels.add(label_txt)

            spec = {
                "kind": "gen",
                "fam": fam,
                "w1": w1,
                "w2": w2,
                "k": k_len,
                "thr": thr_pct / 100.0,
                "decay": decay,
                "tie": tie_mode,
                "mod_div": mod_div,
                "sig": sig,
            }
            strategies.append((label_txt, spec))
            agent_num += 1
            created = True
            break

        if not created:
            raise RuntimeError("Unable to generate 1000 unique strategy signatures.")

    return strategies


STRATEGY_DEFS: List[Tuple[str, Dict[str, Any]]] = _build_unique_1000_strategies()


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


def _fmt_amt(val: Any) -> str:
    return f"{int(round(float(val))):,}"


def _compute_block_steps_from_balance(balance: float, num_blocks: int = 4) -> List[List[int]]:
    """
    Balance ကို Block Martingale (3 blocks: 1:2:4 => sum 7; 4 blocks: 1:2:4:8 => sum 15) နှင့်
    Block တစ်ခုချင်းစီ၏ Level 3 ခု (1:2:4 => sum 7) အလိုက် ပြန်ခွဲထုတ်သည်။
    """
    n_blk = 4 if int(num_blocks) == 4 else 3
    block_weights = [1, 2, 4, 8] if n_blk == 4 else [1, 2, 4]
    level_sum = sum(LEVEL_3_MULTS)
    block_sum = sum(block_weights)
    total_units = block_sum * level_sum

    safe_bal = max(0.0, float(balance))
    if safe_bal <= 0:
        return [row[:] for row in (DEFAULT_BLOCK_STEPS_4 if n_blk == 4 else DEFAULT_BLOCK_STEPS_3)]

    unit_x = safe_bal / float(total_units)
    if safe_bal >= total_units * 100:
        base_x = max(100, int(math.floor(unit_x / 100.0)) * 100)
    elif safe_bal >= total_units:
        base_x = max(1, int(math.floor(unit_x)))
    else:
        base_x = 1

    rows: List[List[int]] = []
    for bw in block_weights:
        l1 = max(1, int(base_x * bw))
        row = [max(1, int(l1 * m)) for m in LEVEL_3_MULTS]
        rows.append(row)
    return rows


class VirtualAgentState:
    def __init__(self, agent_id: int, name: str) -> None:
        self.agent_id: int = agent_id
        self.code: str = f"A{agent_id:04d}"
        self.name: str = name
        self.block_index: int = 0
        self.level: int = 1
        self.range_wins: int = 0
        self.waiting_for_5_wins: bool = False
        self.wait_5_wins: int = 0
        self.pending_block_target: int = 0
        self.total_wins: int = 0
        self.total_losses: int = 0
        self.pending_issue: str = ""
        self.pending_side: str = "B"
        self.pending_level: int = 1
        self.pending_in_range: bool = False
        self.signal_history: List[Dict[str, Any]] = []
        self.prediction_history: List[Dict[str, Any]] = []
        self.win_loss_history: List[Dict[str, Any]] = []
        self.last_signal: str = ""

    def add_history(self, bucket: List[Dict[str, Any]], item: Dict[str, Any]) -> None:
        bucket.append(item)
        if len(bucket) > 200:
            del bucket[:-200]

    def reset_to_b1(self) -> None:
        self.block_index = 0
        self.level = 1
        self.range_wins = 0
        self.waiting_for_5_wins = False
        self.wait_5_wins = 0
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

        self.active_game: str = DEFAULT_ACTIVE_GAME
        self.trx_signal_source: str = DEFAULT_TRX_SOURCE
        self.signal_on: bool = True
        self.auto_bet_on: bool = AUTO_START_BET
        self.mode: str = DEFAULT_MODE
        self.bet_direction: str = "FOLLOW"
        self.auto_flip_2blocks: bool = True
        self.b0_gate_on: bool = False

        self.mode_menu_open: bool = False
        self.range_menu_open: bool = False
        self.entry_menu_open: bool = False

        self.entry_block: int = DEFAULT_ENTRY_BLOCK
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
        self.awaiting_entry_block: bool = False

        self.range_label: str = "2-4"
        self.level_min: int = 2
        self.level_max: int = 4
        self.current_level: int = 1
        self.rev_level: int = 1
        self.block_index: int = 0
        self.block_steps: List[List[int]] = _compute_block_steps_from_balance(10_000_000.0, 4)

        self.waiting_for_5_wins: bool = False
        self.signal_win_streak: int = 0
        self.pending_block_target_after_5_wins: int = 0
        self.resume_b1_after_5_wins: bool = False
        self.consecutive_lost_blocks: int = 0
        self.flip_direction_on_next_block: bool = False
        self.block_wins_count: int = 0

        self.agents: List[VirtualAgentState] = [
            VirtualAgentState(i + 1, STRATEGY_DEFS[i][0]) for i in range(TOTAL_AGENTS_COUNT)
        ]
        self.lead_agent_id: int = 1
        self.locked_agent_id: Optional[int] = None
        self.load_agent_state()

    def save_agent_state(self) -> None:
        payload = {
            "version": 1,
            "locked_agent_id": self.locked_agent_id,
            "agents": [{
                "agent_id": a.agent_id, "block_index": a.block_index, "level": a.level,
                "range_wins": a.range_wins, "waiting_for_5_wins": a.waiting_for_5_wins,
                "wait_5_wins": a.wait_5_wins, "pending_block_target": a.pending_block_target,
                "total_wins": a.total_wins, "total_losses": a.total_losses,
                "pending_issue": a.pending_issue, "pending_side": a.pending_side,
                "pending_level": a.pending_level, "pending_in_range": a.pending_in_range,
                "signal_history": a.signal_history[-200:],
                "prediction_history": a.prediction_history[-200:],
                "win_loss_history": a.win_loss_history[-200:], "last_signal": a.last_signal,
            } for a in self.agents]
        }
        tmp = AGENT_STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, AGENT_STATE_FILE)
        except Exception as exc:
            print(f"[AGENT_STATE_SAVE_ERROR] {type(exc).__name__}: {exc}", flush=True)

    def load_agent_state(self) -> None:
        try:
            with open(AGENT_STATE_FILE, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.locked_agent_id = payload.get("locked_agent_id")
            for row in payload.get("agents", []):
                aid = int(row.get("agent_id", 0))
                ag = self.get_agent(aid)
                if ag is None:
                    continue
                for key in ("block_index", "level", "range_wins", "wait_5_wins", "pending_block_target", "total_wins", "total_losses", "pending_level"):
                    if key in row:
                        setattr(ag, key, int(row[key]))
                for key in ("waiting_for_5_wins", "pending_in_range"):
                    if key in row:
                        setattr(ag, key, bool(row[key]))
                for key in ("pending_issue", "pending_side", "last_signal"):
                    if key in row:
                        setattr(ag, key, str(row[key]))
                for key in ("signal_history", "prediction_history", "win_loss_history"):
                    if isinstance(row.get(key), list):
                        setattr(ag, key, row[key][-200:])
            print(f"[AGENT_STATE_LOAD] restored {len(payload.get('agents', []))} agents", flush=True)
        except FileNotFoundError:
            pass
        except Exception as exc:
            print(f"[AGENT_STATE_LOAD_ERROR] {type(exc).__name__}: {exc}", flush=True)

        self.last_seen_issue: str = ""
        self.last_sent_signal_issue: str = ""
        self.pending_bet: Optional[Dict[str, Any]] = None
        self.pending_signal: Optional[Dict[str, Any]] = None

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

    def current_block_number(self) -> int:
        return self.block_index + 1

    def is_real_entry_active(self, agent: Optional[VirtualAgentState] = None) -> bool:
        if self.mode != "REAL":
            return False
        if agent is not None:
            return agent.block_index + 1 >= self.entry_block
        return self.current_block_number() >= self.entry_block

    def get_agent(self, agent_id: Optional[int]) -> Optional[VirtualAgentState]:
        if agent_id is None:
            return None
        idx = agent_id - 1
        if 0 <= idx < len(self.agents):
            return self.agents[idx]
        return None

    def resolve_entry_locked_agent(
        self,
        target_block_idx: Optional[int] = None,
    ) -> Tuple[Optional[VirtualAgentState], List[VirtualAgentState], str]:
        """
        Entry Block (ဥပမာ B6 => block_index = 5) ရောက်လာသော Agent ကို ဖမ်းယူပြီး
        5 win ပြည့်၍ Block 1 ပြန်ဆင်းသွားပါက lock ဖြုတ်ကာ နောက် agent ကို ထပ်စောင့်သည်။
        """
        desired_b = max(0, (self.entry_block - 1) if target_block_idx is None else int(target_block_idx))

        if self.locked_agent_id is not None:
            cur_ag = self.get_agent(self.locked_agent_id)
            if cur_ag is None:
                self.locked_agent_id = None
            elif (
                cur_ag.block_index == 0
                and not cur_ag.waiting_for_5_wins
                and cur_ag.range_wins == 0
                and cur_ag.level == 1
            ):
                self.locked_agent_id = None
            else:
                return cur_ag, [cur_ag], "LOCKED"

        candidates = [
            a for a in self.agents
            if a.block_index == desired_b and not a.waiting_for_5_wins
        ]
        if not candidates:
            return None, [], "WAITING_ENTRY"

        chosen = random.choice(candidates)
        self.locked_agent_id = chosen.agent_id
        reason = "RANDOM_MULTI" if len(candidates) > 1 else "SINGLE_ENTRY"
        return chosen, candidates, reason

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
        if not self.is_real_entry_active():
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

    def step_amount_for_level(self, lvl: int, block_index: Optional[int] = None) -> float:
        """
        Range (ဥပမာ 2-4) အတွင်း စထိုးသည့် lvl == level_min (ဥပမာ L2) တွင်
        လက်ရှိ Block ၏ L1 (row[0]) ပမာဏမှ စတင်ပြီး range ထဲ ဆက်တက်ပါက row[1], row[2] သုံးသည်။
        """
        if not self.block_steps:
            self.block_steps = _compute_block_steps_from_balance(
                self.split_working_balance(), self.real_block_count
            )
        use_block = self.block_index if block_index is None else int(block_index)
        b_idx = max(0, min(len(self.block_steps) - 1, use_block))
        row = self.block_steps[b_idx]
        rel_step = max(0, int(lvl) - int(self.level_min))
        if rel_step < len(row):
            return float(row[rel_step])
        extra = rel_step - (len(row) - 1)
        return float(row[-1] * (2 ** extra))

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
            return "B" if (agent_id % 2 == 0) else "S"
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

        raw_pred: str = last_bs

        if kind == "base":
            bid = int(spec.get("base_id", 1))
            if bid == 1:
                raw_pred = last_bs
            elif bid == 2:
                raw_pred = last_bs if _streak_len() >= 2 else opp_bs
            elif bid == 3:
                raw_pred = last_bs if _streak_len() >= 3 else opp_bs
            elif bid == 4:
                w = bs_seq[-5:]
                raw_pred = "B" if w.count("B") >= w.count("S") else "S"
            elif bid == 5:
                w = bs_seq[-10:]
                raw_pred = "B" if w.count("B") >= w.count("S") else "S"
            elif bid == 6:
                w = bs_seq[-8:]
                sb = sum((0.85 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "B")
                ss = sum((0.85 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "S")
                raw_pred = "B" if sb >= ss else "S"
            elif bid == 7:
                raw_pred = opp_bs
            elif bid == 8:
                raw_pred = opp_bs if _streak_len() >= 2 else last_bs
            elif bid == 9:
                raw_pred = opp_bs if _streak_len() >= 3 else last_bs
            elif bid == 10:
                raw_pred = opp_bs if _streak_len() >= 4 else last_bs
            elif bid == 11:
                w = bs_seq[-10:]
                br = w.count("B") / max(1, len(w))
                raw_pred = "S" if br >= 0.70 else ("B" if br <= 0.30 else opp_bs)
            elif bid == 12:
                w = bs_seq[-20:]
                br = w.count("B") / max(1, len(w))
                raw_pred = "S" if br >= 0.65 else ("B" if br <= 0.35 else last_bs)
            elif bid == 13:
                raw_pred = opp_bs
            elif bid == 14:
                if n >= 3 and bs_seq[-2] == bs_seq[-3] and bs_seq[-1] != bs_seq[-2]:
                    raw_pred = last_bs
                else:
                    raw_pred = opp_bs
            elif bid == 15:
                raw_pred = opp_bs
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
                        raw_pred = "B" if cb > cs else "S"
            elif bid == 16:
                raw_pred = last_bs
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
                        raw_pred = "B" if cb > cs else "S"
            elif bid == 17:
                raw_pred = opp_bs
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
                        raw_pred = "B" if cb > cs else "S"
            elif bid == 18:
                if n >= 6:
                    half = bs_seq[-3:]
                    mirrored = ["S" if x == "B" else "B" for x in reversed(half)]
                    raw_pred = mirrored[0]
                else:
                    raw_pred = opp_bs
            elif bid == 19:
                raw_pred = last_bs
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
                        raw_pred = "B" if cb > cs else "S"
            elif bid == 20:
                raw_pred = "B" if (sum(seq[-3:]) % 2 == 0) else "S"
            elif bid == 21:
                w = seq[-5:]
                raw_pred = "S" if (sum(w) / max(1, len(w))) >= 4.5 else "B"
            elif bid == 22:
                primes = {2, 3, 5, 7}
                w = seq[-8:]
                p_cnt = sum(1 for d in w if d in primes)
                raw_pred = "B" if p_cnt >= (len(w) - p_cnt) else "S"
            elif bid == 23:
                ld = seq[-1] if seq else 5
                if ld in (0, 1):
                    raw_pred = "B"
                elif ld in (8, 9):
                    raw_pred = "S"
                else:
                    raw_pred = opp_bs
            elif bid == 24:
                w = seq[-6:]
                odd_big = sum(1 for d in w if d >= 5 and d % 2 == 1)
                even_small = sum(1 for d in w if d < 5 and d % 2 == 0)
                raw_pred = "S" if odd_big >= even_small else "B"
            elif bid == 25:
                w = bs_seq[-12:]
                sb = sum((0.9 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "B")
                ss = sum((0.9 ** (len(w) - 1 - i)) for i, x in enumerate(w) if x == "S")
                raw_pred = "S" if sb > ss + 0.6 else ("B" if ss > sb + 0.6 else opp_bs)
            elif bid == 26:
                acc = 0.0
                for i, d in enumerate(seq[-15:]):
                    acc = math.tanh(0.65 * acc + ((d - 4.5) / 4.5) * (0.8 + 0.1 * (i % 5)))
                raw_pred = "B" if acc >= 0 else "S"
            elif bid == 27:
                w = bs_seq[-20:]
                p_b = (w.count("B") + 2) / (len(w) + 4)
                raw_pred = "S" if p_b >= 0.56 else ("B" if p_b <= 0.44 else last_bs)
            elif bid == 28:
                w = bs_seq[-10:]
                p = w.count("B") / max(1, len(w))
                ent = -(p * math.log2(p) + (1 - p) * math.log2(1 - p)) if 0 < p < 1 else 0.0
                raw_pred = last_bs if ent < 0.72 else opp_bs
            else:
                w = [1.0 if x == "B" else -1.0 for x in bs_seq[-20:]]
                mean = sum(w) / max(1, len(w))
                var = sum((x - mean) ** 2 for x in w) / max(1, len(w))
                std = math.sqrt(var) if var > 0 else 1.0
                z = mean / std
                if z >= 0.85:
                    raw_pred = "S"
                elif z <= -0.85:
                    raw_pred = "B"
                else:
                    raw_pred = opp_bs
        else:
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
                raw_pred = last_bs if _streak_len() >= k_len else fallback
            elif fam == "streak_break":
                raw_pred = opp_bs if _streak_len() >= k_len else fallback
            elif fam == "maj_trend":
                win_slice = bs_seq[-w2:]
                br = win_slice.count("B") / max(1, len(win_slice))
                if br >= thr:
                    raw_pred = "B"
                elif br <= (1.0 - thr):
                    raw_pred = "S"
                else:
                    raw_pred = fallback
            elif fam == "maj_rev":
                win_slice = bs_seq[-w2:]
                br = win_slice.count("B") / max(1, len(win_slice))
                if br >= thr:
                    raw_pred = "S"
                elif br <= (1.0 - thr):
                    raw_pred = "B"
                else:
                    raw_pred = fallback
            elif fam == "exp_decay":
                win_slice = bs_seq[-w1:]
                sb = sum((decay ** (len(win_slice) - 1 - i)) for i, x in enumerate(win_slice) if x == "B")
                ss = sum((decay ** (len(win_slice) - 1 - i)) for i, x in enumerate(win_slice) if x == "S")
                if abs(sb - ss) < 0.05:
                    raw_pred = fallback
                else:
                    raw_pred = "B" if sb > ss else "S"
            elif fam == "ngram_match":
                scope = bs_seq[-max(k_len + 2, w2):]
                m_len = len(scope)
                raw_pred = fallback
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
                        raw_pred = "B" if cb > cs else "S"
            elif fam == "digit_sum":
                d_slice = seq[-w1:] if seq else [0]
                raw_pred = "B" if ((sum(d_slice) + agent_id + k_len) % mod_div) < (mod_div / 2.0) else "S"
            elif fam == "digit_avg":
                d_slice = seq[-w1:] if seq else [4]
                w_sum = sum((decay ** (len(d_slice) - 1 - i)) * d for i, d in enumerate(d_slice))
                w_tot = sum((decay ** (len(d_slice) - 1 - i)) for i in range(len(d_slice)))
                avg = w_sum / max(0.001, w_tot)
                raw_pred = "S" if avg >= 4.5 else "B"
            elif fam == "odd_even_mix":
                d_slice = seq[-w2:] if seq else [0]
                odd_cnt = sum(1 for d in d_slice if d % 2 == 1)
                even_cnt = len(d_slice) - odd_cnt
                if odd_cnt == even_cnt:
                    raw_pred = fallback
                else:
                    raw_pred = "B" if odd_cnt > even_cnt else "S"
            elif fam == "zscore_band":
                win_slice = [1.0 if x == "B" else -1.0 for x in bs_seq[-w2:]]
                mean = sum(win_slice) / max(1, len(win_slice))
                var = sum((x - mean) ** 2 for x in win_slice) / max(1, len(win_slice))
                std = math.sqrt(var) if var > 0 else 1.0
                z = mean / std
                z_cut = max(0.35, (thr - 0.5) * 4.0)
                if z >= z_cut:
                    raw_pred = "S"
                elif z <= -z_cut:
                    raw_pred = "B"
                else:
                    raw_pred = fallback
            elif fam == "entropy_switch":
                win_slice = bs_seq[-w1:]
                p = win_slice.count("B") / max(1, len(win_slice))
                ent = -(p * math.log2(p) + (1 - p) * math.log2(1 - p)) if 0 < p < 1 else 0.0
                raw_pred = last_bs if ent < thr else opp_bs
            else:
                acc = 0.0
                for i, d in enumerate(seq[-w1:]):
                    acc = math.tanh(decay * acc + ((d - 4.5) / 4.5) * (0.75 + 0.05 * ((i + k_len) % 6)))
                if abs(acc) < 0.02:
                    raw_pred = fallback
                else:
                    raw_pred = "B" if acc >= 0 else "S"

        return raw_pred

    def compute_all_agent_predictions(self, items: List[Dict[str, Any]]) -> Dict[int, str]:
        seq, bs_seq = self._extract_ordered_seq(items)
        preds: Dict[int, str] = {}
        for aid in range(1, TOTAL_AGENTS_COUNT + 1):
            preds[aid] = self._predict_single_agent(aid, seq, bs_seq, "B")
        return preds

    def predict_side(self, items: List[Dict[str, Any]]) -> Tuple[str, int, int, int, int]:
        if not isinstance(items, list) or not items:
            return "B", 55, 55, 55, 65

        preds = self.compute_all_agent_predictions(items)
        side = preds.get(1, "B")

        tot = float(TOTAL_AGENTS_COUNT)
        b_cnt = sum(1 for v in preds.values() if v == "B")
        maj = max(b_cnt, TOTAL_AGENTS_COUNT - b_cnt)
        wr = int(max(55, min(88, round(50 + (maj / tot) * 35))))
        ctwf = int(max(55, min(90, round((b_cnt / tot) * 100 if side == "B" else ((TOTAL_AGENTS_COUNT - b_cnt) / tot) * 100))))
        ctwd = int(max(55, min(90, round(55 + (abs(b_cnt - (TOTAL_AGENTS_COUNT - b_cnt)) / tot) * 30))))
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
    state.entry_menu_open = False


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
                ["1-3", "2-4"],
                ["3-5", "4-6"],
                ["5-7", "Back"],
            ],
            resize_keyboard=True,
        )

    if state.entry_menu_open:
        return ReplyKeyboardMarkup(
            [
                ["B3", "B4"],
                ["B5", "B6"],
                ["B7", "B8"],
                ["B9", "Back"],
            ],
            resize_keyboard=True,
        )

    trx_btn = "TRX [Active]" if state.active_game == "TRX" else "TRX"
    wingo_btn = "WINGO [Active]" if state.active_game == "WINGO" else "WINGO"
    src_btn = f"SigSrc: {state.active_trx_source_info()['short']}"
    blk_cnt_btn = f"Blocks: {state.real_block_count}"
    entry_btn = f"Entry: B{state.entry_block}"
    dir_btn = f"Sig: {state.bet_direction}"
    flip_btn = "Flip2B: ON" if state.auto_flip_2blocks else "Flip2B: OFF"
    b0_btn = "B0: ON" if state.b0_gate_on else "B0: OFF"
    tgt_btn = "Target: OFF" if state.target_balance is None else f"Target: {state.target_balance:,.0f}"
    split_btn = "Split: ON" if state.split_active else "Split: OFF"

    return ReplyKeyboardMarkup(
        [
            ["Start", "Stop"],
            ["Info", "Balance"],
            [trx_btn, wingo_btn],
            [blk_cnt_btn, entry_btn],
            ["Range", "Mode"],
            ["Agents", src_btn],
            [dir_btn, flip_btn],
            [b0_btn, tgt_btn],
            [split_btn, "Rebalance"],
            ["Login", "Reset"],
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


def _format_step_rows_lines(bal: float, steps_rows: List[List[int]], num_blocks: int) -> List[str]:
    div_val = 15 if int(num_blocks) == 4 else 7
    ratio_lbl = "1:2:4:8" if int(num_blocks) == 4 else "1:2:4"
    lines: List[str] = []
    for b_idx, row in enumerate(steps_rows):
        steps_str = " / ".join(_fmt_amt(a) for a in row)
        lines.append(f"Block {b_idx + 1} (L1/L2/L3): {steps_str}")
    total_sum = sum(int(x) for row in steps_rows for x in row)
    lines.append(f"စုစုပေါင်း: {_fmt_amt(total_sum)} (Block {ratio_lbl} | L3 1:2:4 | Div {div_val * 7} | Bal: {bal:,.2f})")
    return lines


def _apply_rebalance_for_balance(bal: float) -> str:
    state.block_steps = _compute_block_steps_from_balance(bal, state.real_block_count)
    state.last_rebalance_balance = bal
    lines = [f"Bal: {bal:,.2f} (10% Next: {bal * 1.10:,.2f} | Blocks: {state.real_block_count} | Entry: B{state.entry_block})"]
    if state.split_active and state.reserved_balance > 0:
        lines.append(f"Reserved (50%): {state.reserved_balance:,.2f}")
    lines.extend(_format_step_rows_lines(bal, state.block_steps, state.real_block_count))
    return "\n".join(lines)


async def _set_block_count(update: Update, count: Optional[int] = None) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()

    if count in (3, 4):
        state.real_block_count = int(count)
    else:
        state.real_block_count = 3 if int(state.real_block_count) == 4 else 4

    if state.mode == "REAL":
        await _fetch_real_balance_cached(force=True)

    bal = state.split_working_balance()
    state.block_steps = _compute_block_steps_from_balance(bal, state.real_block_count)
    if state.block_index >= len(state.block_steps):
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.block_wins_count = 0

    ratio_lbl = "1:2:4:8" if state.real_block_count == 4 else "1:2:4"
    rows_txt = "\n".join(_format_step_rows_lines(bal, state.block_steps, state.real_block_count))
    if update.message:
        await update.message.reply_text(
            f"{E_BRICK} Blocks: {state.real_block_count} ({ratio_lbl} Block Martingale | L1/L2/L3 1:2:4 | {state.mode}):\n{rows_txt}",
            reply_markup=_reply_keyboard(),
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
        state.block_armed_by_loss = not state.b0_gate_on

    details = _apply_rebalance_for_balance(bal)
    return True, f"Rebalanced ({state.mode}) -> B{state.current_block_number()} / L{state.active_bet_level()}\n{details}"


async def _check_auto_rebalance_10pct(app: Application) -> None:
    if state.waiting_for_5_wins:
        return
    if state.mode == "REAL":
        await _fetch_real_balance_cached(force=True)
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
    cur_b = state.current_block_number()
    real_active = state.is_real_entry_active()
    locked_ag = state.get_agent(state.locked_agent_id)
    lock_txt = (
        f"Locked Agent: {locked_ag.code} (B{locked_ag.block_index + 1}/L{locked_ag.level}, Wait5:{locked_ag.wait_5_wins}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}, RngW:{locked_ag.range_wins}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET})"
        if locked_ag is not None
        else f"Locked Agent: NONE (Waiting Entry B{state.entry_block})"
    )
    if state.waiting_for_5_wins:
        phase_txt = (
            f"{E_WAIT} Waiting {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins to advance B{cur_b} -> B{state.pending_block_target_after_5_wins + 1}: "
            f"{state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}"
        )
    else:
        exec_txt = "REAL LIVE" if real_active else "VIRTUAL (Silent)"
        phase_txt = (
            f"{E_PIN} Active Block: B{cur_b} (Entry: B{state.entry_block} | {exec_txt}) | "
            f"Range({state.range_label}) Wins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}"
        )

    top_agents = sorted(
        state.agents,
        key=lambda a: (a.block_index, a.level, a.win_rate_pct()),
        reverse=True,
    )[:8]
    rows = [
        f"{a.code}: B{a.block_index + 1} L{a.level} (WR {a.win_rate_pct()}%)"
        for a in top_agents
    ]
    return (
        f"{E_ROBOT} {TOTAL_AGENTS_COUNT} Strategy Agents (Blocks: {state.real_block_count} | Entry: B{state.entry_block} | Range {state.range_label})\n"
        f"{lock_txt}\n"
        f"{phase_txt}\n\n"
        f"{E_INFO} Top 8 by Block/Level:\n" + "\n".join(f" {r}" for r in rows)
    )


def _format_info_text() -> str:
    cur_b = state.current_block_number()
    real_active = state.is_real_entry_active()
    if state.mode == "REAL":
        exec_badge = f"REAL-ACTIVE (B{cur_b}>=B{state.entry_block})" if real_active else f"VIRTUAL-SILENT (B{cur_b}<B{state.entry_block})"
    else:
        exec_badge = "VIRTUAL"

    mode_str = f"{state.mode} / {exec_badge} ({'RUN' if state.auto_bet_on else 'STOP'})"
    sig_str = f"ON ({WINGO_POLL_INTERVAL:g}s)" if state.signal_on else "OFF"
    trx_listener_str = "Connected" if state.telethon_connected else "Offline"
    src_info = state.active_trx_source_info()
    if state.active_game == "TRX":
        arm_str = "Armed" if state.trx_armed_by_win else "Wait-1st-WIN"
        game_label = f"TRX Direct Bet ({src_info['short']} #{src_info['topic_id']} | {trx_listener_str} | {arm_str})"
    else:
        game_label = f"WINGO 30S (Blocks:{state.real_block_count} | Entry:B{state.entry_block} | Range:{state.range_label})"

    bal_val = state.active_balance()
    tgt_str = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
    dir_label = "FOLLOW (အတည့်)" if state.bet_direction == "FOLLOW" else "REVERSE (ပြောင်းပြန်)"
    flip_cfg = "ON" if state.auto_flip_2blocks else "OFF"
    b0_cfg = "ON" if state.b0_gate_on else "OFF"
    active_lvl = state.active_bet_level()

    locked_ag = state.get_agent(state.locked_agent_id)
    lock_line = (
        f"{E_PIN} Locked: {locked_ag.code} (B{locked_ag.block_index + 1}/L{locked_ag.level} | W5:{locked_ag.wait_5_wins}/5 | RW:{locked_ag.range_wins}/5)\n"
        if locked_ag is not None
        else f"{E_PIN} Locked: NONE (Waiting Entry B{state.entry_block})\n"
    )

    tot_games = state.wins + state.losses
    wr = int(round((state.wins / tot_games) * 100)) if tot_games > 0 else 62

    if state.waiting_for_5_wins:
        status_line = (
            f"{E_WAIT} Wait {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins before B{state.pending_block_target_after_5_wins + 1}: "
            f"{state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"
        )
    elif state.b0_gate_on and real_active and not state.block_armed_by_loss:
        status_line = f"{E_WAIT} B0 (Wait loss -> {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B1)\n"
    else:
        status_line = (
            f"{E_PIN} Block: B{cur_b} (Blocks: {state.real_block_count} | Entry: B{state.entry_block}) | "
            f"Range({state.range_label}) Wins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"
        )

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

    ratio_lbl = "1:2:4:8" if state.real_block_count == 4 else "1:2:4"
    step_lines: List[str] = [f"{E_BRICK} Blocks: {state.real_block_count} ({ratio_lbl} Block | L3 1:2:4):"]
    for b_idx, row in enumerate(state.block_steps):
        b_mark = f" {E_WIN}" if b_idx == state.block_index else ""
        parts = []
        for l_idx, amt in enumerate(row):
            l_mark = "*" if (b_idx == state.block_index and (l_idx + 1) == active_lvl) else ""
            parts.append(f"L{l_idx + 1}:{_fmt_amt(amt)}{l_mark}")
        step_lines.append(f"  B{b_idx + 1}: {' / '.join(parts)}{b_mark}")

    return (
        f"{E_INFO} INFO (Blocks: {state.real_block_count} | Entry: B{state.entry_block} | Range {state.range_label})\n"
        f"{E_GAME} Game: {game_label} | {E_ROBOT} {mode_str} | {E_SIGNAL} Sig: {sig_str}\n"
        f"{lock_line}"
        f"{E_CHART} WR: {wr}% | {E_PIN} BetL{active_lvl} (SigL{state.current_level}) | Range: {state.range_label} | B{cur_b}\n"
        f"{E_TARGET} Bet Mode: {dir_label}\n"
        f"{lost_blk_line}"
        f"{status_line}"
        f"{split_line}"
        f"{E_MONEY} Bal: {bal_val:,.2f} | {E_CASH} P/L: {state.net_pnl:+.2f} | {E_TARGET} TgtBal: {tgt_str}\n\n"
        + "\n".join(step_lines)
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


def _enter_block_1_after_5_range_wins(app: Application, game_tag: str) -> None:
    state.block_index = 0
    state.current_level = 1
    state.rev_level = 1
    state.block_wins_count = 0
    state.waiting_for_5_wins = False
    state.signal_win_streak = 0
    state.pending_block_target_after_5_wins = 0
    state.resume_b1_after_5_wins = False
    state.consecutive_lost_blocks = 0
    state.flip_direction_on_next_block = False
    for ag in state.agents:
        ag.reset_to_b1()


async def _apply_win_progression(app: Application, game_tag: str, in_range: bool) -> None:
    if state.waiting_for_5_wins:
        state.signal_win_streak += 1
        if state.signal_win_streak >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
            max_idx = max(0, len(state.block_steps) - 1)
            raw_target = max(state.block_index + 1, state.pending_block_target_after_5_wins)
            target_b = min(max_idx, raw_target)
            state.block_index = target_b
            state.current_level = 1
            state.rev_level = 1
            state.block_wins_count = 0
            state.waiting_for_5_wins = False
            state.signal_win_streak = 0
            state.pending_block_target_after_5_wins = 0
            if state.resume_b1_after_5_wins and target_b == 0:
                state.block_armed_by_loss = True
                state.resume_b1_after_5_wins = False
            flip_msg = _maybe_flip_direction_on_next_block()
            new_b = state.current_block_number()
            exec_note = "REAL LIVE" if state.is_real_entry_active() else "VIRTUAL (Silent)"
            await _send_bet_log(
                app,
                f"{E_WIN} [{game_tag}] {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins completed! "
                f"Advanced to B{new_b} (L1 | {exec_note}). Now collect {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins inside Range {state.range_label} (0/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}){flip_msg}.",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WAIT} [{game_tag}] {state.bet_direction} Win {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} "
                f"(Waiting {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins before B{state.pending_block_target_after_5_wins + 1}).",
            )
        return

    if not in_range:
        return

    state.block_wins_count += 1
    if state.block_wins_count >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
        done_b = state.current_block_number()
        _enter_block_1_after_5_range_wins(app, game_tag)
        await _send_bet_log(
            app,
            f"{E_CELEB} [{game_tag}] {REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins inside Range {state.range_label} on B{done_b} completed! "
            f"Returning to B1 (L1 | VIRTUAL silent mode; REAL waits for Entry B{state.entry_block}).",
        )
    else:
        await _send_bet_log(
            app,
            f"{E_PIN} [{game_tag}] B{state.current_block_number()} Range({state.range_label}) Win: "
            f"{state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}",
        )


async def _apply_loss_progression(app: Application, game_tag: str, prev_lvl: int, in_range: bool) -> None:
    if state.waiting_for_5_wins:
        return
    if not in_range:
        return

    next_lvl = prev_lvl + 1
    if next_lvl <= state.level_max:
        state.current_level = next_lvl
        state.rev_level = next_lvl
        return

    state.current_level = 1
    state.rev_level = 1
    state.block_wins_count = 0

    if state.b0_gate_on and state.is_real_entry_active() and not state.block_armed_by_loss:
        state.block_index = 0
        state.waiting_for_5_wins = True
        state.signal_win_streak = 0
        state.pending_block_target_after_5_wins = 0
        state.resume_b1_after_5_wins = True
        await _send_bet_log(
            app,
            f"{E_WAIT} [{game_tag}] B0 loss up to L{state.level_max} completed! "
            f"Waiting for {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins before B1 (L1).",
        )
        return

    flip_note = ""
    if state.auto_flip_2blocks:
        state.consecutive_lost_blocks += 1
        if state.consecutive_lost_blocks >= BLOCKS_TO_FLIP_DIRECTION:
            state.flip_direction_on_next_block = True
            next_dir = "REVERSE" if state.bet_direction == "FOLLOW" else "FOLLOW"
            flip_note = f" [{BLOCKS_TO_FLIP_DIRECTION} blocks lost -> will switch {state.bet_direction} to {next_dir} after {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins]"

    max_idx = max(0, len(state.block_steps) - 1)
    if state.block_index >= max_idx:
        bal = state.split_working_balance()
        _enter_block_1_after_5_range_wins(app, game_tag)
        details = _apply_rebalance_for_balance(bal)
        await _send_bet_log(
            app,
            f"{E_WARN} [{game_tag}] Max Block B{max_idx + 1} (L{state.level_max}) lost!{flip_note} "
            f"Resetting to B1 (L1) & rebalanced:\n{details}",
        )
        return

    next_b_idx = min(max_idx, state.block_index + 1)
    state.waiting_for_5_wins = True
    state.signal_win_streak = 0
    state.pending_block_target_after_5_wins = next_b_idx

    await _send_bet_log(
        app,
        f"{E_WARN} [{game_tag}] B{state.current_block_number()} (up to L{state.level_max}) lost!{flip_note} "
        f"Waiting {REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins (0/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}) before advancing to B{next_b_idx + 1} (L1).",
    )


def _update_virtual_agents_on_result(latest_issue: str, latest_bs: str) -> None:
    max_b_idx = max(0, len(state.block_steps) - 1, state.entry_block - 1)
    for ag in state.agents:
        if not ag.pending_issue or not _issue_matches(ag.pending_issue, latest_issue):
            continue
        p_side = ag.pending_side
        p_lvl = ag.pending_level
        p_in_range = ag.pending_in_range
        ag.pending_issue = ""
        won = (p_side == latest_bs)
        ag.add_history(ag.win_loss_history, {"issue": latest_issue, "result": latest_bs, "prediction": p_side, "outcome": "WIN" if won else "LOSS", "block": ag.block_index + 1, "level": p_lvl, "recovery": ag.waiting_for_5_wins})
        if won:
            ag.total_wins += 1
            if ag.waiting_for_5_wins:
                ag.wait_5_wins += 1  # cumulative wins; outside-range wins count too
                if ag.wait_5_wins >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
                    target_b = min(max_b_idx, max(ag.block_index + 1, ag.pending_block_target))
                    ag.block_index = target_b
                    ag.level = 1
                    ag.range_wins = 0
                    ag.waiting_for_5_wins = False
                    ag.wait_5_wins = 0
                    ag.pending_block_target = 0
            else:
                ag.level = 1
                if p_in_range:
                    ag.range_wins += 1
                    if ag.range_wins >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
                        ag.reset_to_b1()
        else:
            ag.total_losses += 1
            if ag.waiting_for_5_wins:
                continue
            next_l = p_lvl + 1
            ag.level = next_l
            if next_l > state.level_max:
                # Leaving the configured range fails this block immediately.
                ag.level = 1
                ag.range_wins = 0
                if ag.block_index >= max_b_idx:
                    ag.reset_to_b1()
                else:
                    ag.waiting_for_5_wins = True
                    ag.wait_5_wins = 0
                    ag.pending_block_target = min(max_b_idx, ag.block_index + 1)
    state.save_agent_state()


async def _settle_pending_if_resolved(app: Application, latest_issue: str, latest_bs: str) -> None:
    short_issue = latest_issue[-3:]
    _update_virtual_agents_on_result(latest_issue, latest_bs)

    sig_pending = state.pending_signal
    sig_won: Optional[bool] = None
    if sig_pending:
        p_issue = str(sig_pending.get("issue", ""))
        if _issue_matches(p_issue, latest_issue):
            state.pending_signal = None
            sig_side = str(sig_pending.get("side", "B")).upper()
            sig_lvl = int(sig_pending.get("level", 1))
            sig_ag_code = str(sig_pending.get("agent_code", "A0001"))
            rev_side = "S" if sig_side == "B" else "B"
            prev_rev_lvl = state.rev_level
            tag = f"{sig_side}{sig_lvl}"
            sig_won = (sig_side == latest_bs)
            rev_won = (rev_side == latest_bs)

            if rev_won:
                state.rev_level = 1

            if sig_won:
                await _send_signal_channel(
                    app,
                    f"{E_WIN} WIN \u2022 {short_issue} (Result: {latest_bs}) | {sig_ag_code} ({tag}) | B{state.current_block_number()} RangeWins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} {E_CELEB}",
                )
                state.current_level = 1
            else:
                await _send_signal_channel(
                    app,
                    f"{E_LOSS} LOSS \u2022 {short_issue} (Result: {latest_bs}) | {sig_ag_code} ({tag}) | B{state.current_block_number()} RangeWins: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}",
                )

            dir_won = rev_won if state.bet_direction == "REVERSE" else sig_won
            dir_prev_lvl = prev_rev_lvl if state.bet_direction == "REVERSE" else sig_lvl
            sig_in_range = (state.level_min <= dir_prev_lvl <= state.level_max)

            if dir_won:
                await _apply_win_progression(app, "WINGO 30S", in_range=sig_in_range)
            else:
                await _apply_loss_progression(app, "WINGO 30S", dir_prev_lvl, in_range=sig_in_range)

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

                await _send_bet_log(
                    app,
                    f"{E_WIN} WIN [WINGO 30S | {mode} | {bet_dir}] \u2022 {short_issue} (Result: {latest_bs}) | +{payout:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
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

    next_issue = str(int(latest_issue) + 1) if latest_issue.isdigit() else latest_issue
    short_next = next_issue[-3:]

    agent_preds = state.compute_all_agent_predictions(items)
    for ag in state.agents:
        p_side = agent_preds.get(ag.agent_id, "B")
        in_rng = (not ag.waiting_for_5_wins) and (state.level_min <= ag.level <= state.level_max)
        ag.pending_issue = next_issue
        ag.pending_side = p_side
        ag.pending_level = ag.level
        ag.pending_in_range = in_rng

    target_b_idx = max(0, state.entry_block - 1)
    chosen_agent, entry_pool, lock_status = state.resolve_entry_locked_agent(target_block_idx=target_b_idx)

    if chosen_agent is not None:
        side = agent_preds.get(chosen_agent.agent_id, "B")
        active_ag_lvl = 1 if chosen_agent.waiting_for_5_wins else chosen_agent.level
        state.current_level = active_ag_lvl
        state.rev_level = active_ag_lvl
        ag_code = (
            f"{chosen_agent.code}(B{chosen_agent.block_index + 1}/L{active_ag_lvl}|"
            f"W5:{chosen_agent.wait_5_wins}/5|RW:{chosen_agent.range_wins}/5|{lock_status}:{len(entry_pool)})"
        )
    else:
        side, _, _, _, _ = state.predict_side(items)
        ag_code = f"WAIT-B{target_b_idx + 1}(0/{TOTAL_AGENTS_COUNT})"

    bet_side = state.resolve_bet_side(side)
    side_word = "BIG" if bet_side == "B" else "SMALL"

    sig_lvl = state.current_level
    bet_lvl = state.active_bet_level()
    blk = chosen_agent.block_index + 1 if chosen_agent is not None else state.current_block_number()
    is_agent_real = state.is_real_entry_active(chosen_agent)
    if chosen_agent is not None:
        chosen_agent.last_signal = f"{side}{sig_lvl}"
        chosen_agent.add_history(chosen_agent.signal_history, {"issue": next_issue, "signal": chosen_agent.last_signal, "block": blk, "level": sig_lvl})
        chosen_agent.add_history(chosen_agent.prediction_history, {"issue": next_issue, "prediction": side, "block": blk, "level": sig_lvl})

    if next_issue != state.last_sent_signal_issue:
        state.last_sent_signal_issue = next_issue
        state.pending_signal = {
            "issue": next_issue,
            "side": side,
            "level": sig_lvl,
            "agent_code": ag_code,
        }
        if state.signal_on:
            await _send_signal_channel(
                app,
                f"{E_TARGET} {short_next} \u2014 {side_word} (L{sig_lvl}) | {ag_code} [Entry:B{state.entry_block}]",
            )

    if await _check_and_stop_if_target_reached(app, "WINGO 30S"):
        return

    if not state.auto_bet_on:
        return

    if chosen_agent is None:
        return

    if chosen_agent.waiting_for_5_wins:
        await _send_bet_log(
            app,
            f"{E_WAIT} [WINGO 30S | {state.mode} | {state.bet_direction}] \u2022 {short_next} \u2014 "
            f"{chosen_agent.code} waiting {chosen_agent.wait_5_wins}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} wins to B{chosen_agent.block_index + 2}",
        )
        return

    if state.mode == "REAL" and chosen_agent.block_index + 1 >= state.entry_block and not state.block_armed_by_loss and state.b0_gate_on:
        return

    if state.waiting_for_5_wins:
        return

    if bet_lvl < state.level_min or bet_lvl > state.level_max:
        await _send_bet_log(
            app,
            f"{E_WAIT} [WINGO 30S | {state.mode} | {state.bet_direction}] \u2022 {short_next} \u2014 "
            f"L{bet_lvl} ({ag_code} Sig:{side}{sig_lvl} -> Bet:{bet_side}{bet_lvl}) | Outside Range {state.range_label}",
        )
        return

    amt = state.step_amount_for_level(bet_lvl, chosen_agent.block_index)
    if is_agent_real:
        if state.real_balance < amt:
            state.auto_bet_on = False
            await _send_bet_log(app, f"{E_WARN} REAL balance insufficient. Auto-Bet stopped; no virtual bet was placed.")
            return
    elif state.virtual_balance < amt:
        state.auto_bet_on = False
        await _send_bet_log(app, f"{E_WARN} VIRTUAL balance insufficient. Auto-Bet stopped.")
        return

    if BET_DELAY_SEC > 0:
        await asyncio.sleep(BET_DELAY_SEC)

    if is_agent_real:
        print(f"[WINGO_TRY_BET] next={short_next} side={bet_side} lvl=L{bet_lvl} amt={amt} {ag_code}", flush=True)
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
                "in_range": True,
            }
            await _send_bet_log(
                app,
                f"{E_TARGET} BET [WINGO 30S | REAL | {state.bet_direction}] \u2022 {short_next} \u2014 {side_word} (L{bet_lvl} | Range {state.range_label})\n"
                f"{E_PIN} Agent: {ag_code}\n"
                f"{E_MONEY} Amount: {_fmt_amt(amt)} | BotB{blk} (Entry: B{state.entry_block})",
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
            "in_range": True,
        }
        silent_tag = f"REAL->VIRTUAL-SILENT (BotB{blk}<EntryB{state.entry_block})" if state.mode == "REAL" else "VIRTUAL"
        await _send_bet_log(
            app,
            f"{E_TARGET} BET [WINGO 30S | {silent_tag} | {state.bet_direction}] \u2022 {short_next} \u2014 {side_word} (L{bet_lvl} | Range {state.range_label})\n"
            f"{E_PIN} Agent: {ag_code}\n"
            f"{E_MONEY} Amount: {_fmt_amt(amt)} | BotB{blk}",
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
        in_rng = bool(open_bet.get("in_range", state.level_min <= win_lvl <= state.level_max))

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

        await _send_bet_log(
            app,
            f"{E_WIN} WIN [TRX | {mode} | {bet_dir}] \u2022 {suffix} (L{win_lvl} -> L1) | +{payout:.2f}\n"
            f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
        )
        await _apply_win_progression(app, "TRX", in_range=in_rng)
        await _check_auto_rebalance_10pct(app)
        await _check_and_stop_if_target_reached(app, "TRX")
    elif open_step:
        win_lvl = int(open_step.get("level", state.active_bet_level()))
        suffix = str(open_step.get("suffix", "-"))
        in_rng = bool(open_step.get("in_range", state.level_min <= win_lvl <= state.level_max))
        state.current_level = 1
        state.rev_level = 1
        await _send_bet_log(
            app,
            f"{E_WIN} WIN [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} (L{win_lvl} -> L1)",
        )
        await _apply_win_progression(app, "TRX", in_range=in_rng)
        await _check_and_stop_if_target_reached(app, "TRX")
    else:
        state.current_level = 1
        state.rev_level = 1
        if not state.trx_armed_by_win:
            state.trx_armed_by_win = True
            await _send_bet_log(
                app,
                f"{E_WIN} [TRX] First WIN received! Armed & counting signals from L1 (Range {state.range_label} | B{state.current_block_number()}).",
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
        in_rng = bool(open_bet.get("in_range", state.level_min <= prev_lvl <= state.level_max))

        state.net_pnl = round(state.net_pnl - amt, 2)
        state.losses += 1
        await _send_bet_log(
            app,
            f"{E_LOSS} LOSS [TRX | {mode} | {bet_dir}] \u2022 {suffix} (L{prev_lvl}) | -{amt:.2f}\n"
            f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
        )
        await _apply_loss_progression(app, "TRX", prev_lvl, in_range=in_rng)
    elif open_step:
        prev_lvl = int(open_step.get("level", state.active_bet_level()))
        suffix = str(open_step.get("suffix", "-"))
        in_rng = bool(open_step.get("in_range", state.level_min <= prev_lvl <= state.level_max))
        await _send_bet_log(
            app,
            f"{E_LOSS} LOSS [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} (L{prev_lvl})",
        )
        await _apply_loss_progression(app, "TRX", prev_lvl, in_range=in_rng)


async def _execute_trx_direct_bet(app: Application, suffix: str, raw_side: str) -> None:
    if state.active_game != "TRX":
        return

    sig_key = f"{suffix}:{raw_side}"
    if sig_key == state.trx_last_handled_key:
        return
    state.trx_last_handled_key = sig_key

    if not state.trx_armed_by_win:
        return

    cur_num = int(suffix) if suffix.isdigit() else None
    if state.trx_last_signal_num is not None and cur_num is not None and cur_num > state.trx_last_signal_num + 1:
        skipped_cnt = cur_num - state.trx_last_signal_num - 1
        print(f"[TRX_SILENT_SKIP] Skipped {skipped_cnt} rounds silently.", flush=True)
    if cur_num is not None:
        state.trx_last_signal_num = cur_num

    sig_lvl = state.current_level
    bet_lvl = state.active_bet_level()
    bet_side = state.resolve_bet_side(raw_side)
    side_word = "BIG" if bet_side == "B" else "SMALL"
    blk = state.current_block_number()

    if await _check_and_stop_if_target_reached(app, "TRX"):
        return

    if not state.auto_bet_on:
        return

    in_rng = (state.level_min <= bet_lvl <= state.level_max)

    state.trx_open_step = {
        "suffix": suffix,
        "side": bet_side,
        "level": bet_lvl,
        "in_range": in_rng,
    }

    if not state.can_place_block_bet():
        return

    if state.waiting_for_5_wins:
        await _send_bet_log(
            app,
            f"{E_WAIT} [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} \u2014 L{bet_lvl} | Waiting {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} Wins -> B{state.pending_block_target_after_5_wins + 1}",
        )
        return

    if not in_rng:
        await _send_bet_log(
            app,
            f"{E_WAIT} [TRX | {state.mode} | {state.bet_direction}] \u2022 {suffix} \u2014 L{bet_lvl} (Sig:{raw_side}{sig_lvl} -> Bet:{bet_side}{bet_lvl}) | Outside Range {state.range_label}",
        )
        return

    amt = state.step_amount_for_level(bet_lvl)
    if state.virtual_balance < amt:
        state.auto_bet_on = False
        await _send_bet_log(app, f"{E_WARN} [TRX] VIRTUAL balance insufficient. Auto-Bet stopped.")
        return

    if BET_DELAY_SEC > 0:
        await asyncio.sleep(BET_DELAY_SEC)

    if state.is_real_entry_active():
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
                "in_range": True,
            }
            await _send_bet_log(
                app,
                f"{E_TARGET} BET [TRX | REAL | {state.bet_direction}] \u2022 {suffix} \u2014 {side_word} (Sig:{raw_side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
                f"{E_MONEY} Amount: {_fmt_amt(amt)} | B{blk} (Entry: B{state.entry_block})",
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
            "in_range": True,
        }
        silent_tag = f"REAL->VIRTUAL-SILENT (B{blk}<B{state.entry_block})" if state.mode == "REAL" else "VIRTUAL"
        await _send_bet_log(
            app,
            f"{E_TARGET} BET [TRX | {silent_tag} | {state.bet_direction}] \u2022 {suffix} \u2014 {side_word} (Sig:{raw_side}{sig_lvl} | L{bet_lvl} | Range {state.range_label})\n"
            f"{E_MONEY} Amount: {_fmt_amt(amt)} | B{blk}",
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


async def cmd_blocks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arg = (context.args[0] if context.args else "").strip()
    if arg in ("3", "4"):
        await _set_block_count(update, int(arg))
    else:
        await _set_block_count(update, None)


async def _set_entry_block(update: Update, blk_num: int) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.entry_block = max(1, int(blk_num))
    state.locked_agent_id = None
    if update.message:
        await update.message.reply_text(
            f"{E_TARGET} Entry Block set to B{state.entry_block} (Locked agent cleared).\n"
            f"Waiting for an agent reaching B{state.entry_block} to lock & bet inside Range {state.range_label}.",
            reply_markup=_reply_keyboard(),
        )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"{E_ROBOT} Bot Ready (Blocks: {state.real_block_count} | Entry: B{state.entry_block} | Range {state.range_label}).",
            reply_markup=_reply_keyboard(),
        )


async def cmd_login(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.awaiting_username = True
    state.awaiting_password = False
    state.awaiting_target_amount = False
    state.awaiting_entry_block = False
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


async def cmd_agent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    if not update.message:
        return
    if not context.args:
        await update.message.reply_text("အသုံးပြုပုံ: /agent 632")
        return
    try:
        aid = int(context.args[0].strip().upper().replace("A", ""))
    except ValueError:
        await update.message.reply_text("Agent ID ကို /agent 632 ပုံစံနဲ့ ရိုက်ပါ။")
        return
    ag = state.get_agent(aid)
    if ag is None:
        await update.message.reply_text(f"Agent ID သည် 1 မှ {TOTAL_AGENTS_COUNT} အတွင်း ဖြစ်ရပါမယ်။")
        return
    strategy = STRATEGY_DEFS[aid - 1][0]
    def tail(rows: List[Dict[str, Any]]) -> str:
        return "\n".join(str(x) for x in rows[-10:]) if rows else "မရှိသေးပါ"
    msg = (f"{ag.code} | Strategy: {strategy}\nBlock: B{ag.block_index + 1} | Signal: L{ag.level} | Range Wins: {ag.range_wins}/5\n"
           f"Recovery: {'YES' if ag.waiting_for_5_wins else 'NO'} | Recovery Wins: {ag.wait_5_wins}/5\n"
           f"Wins/Losses: {ag.total_wins}/{ag.total_losses} | Win Rate: {ag.win_rate_pct()}%\n"
           f"Last Signal: {ag.last_signal}\n\nSignals (last 10):\n{tail(ag.signal_history)}\n\nPredictions (last 10):\n{tail(ag.prediction_history)}\n\nWin/Loss (last 10):\n{tail(ag.win_loss_history)}")
    await update.message.reply_text(msg[:4000])


async def cmd_real(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.mode = "REAL"
    state.block_armed_by_loss = not state.b0_gate_on
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"Switched to REAL mode (Entry Block: B{state.entry_block} | Current: B{state.current_block_number()}).",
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
    state.block_armed_by_loss = not state.b0_gate_on
    state.resume_b1_after_5_wins = False
    if state.active_game == "TRX":
        state.reset_trx_cycle(require_initial_win=True)
    if update.message:
        await update.message.reply_text(
            f"{E_WIN} Auto-Bet STARTED ({state.active_game} | {state.mode} | Blocks:{state.real_block_count} | Entry:B{state.entry_block} | Range {state.range_label}).",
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

    if state.awaiting_entry_block:
        state.awaiting_entry_block = False
        cleaned = raw.lower().replace("b", "").strip()
        try:
            b_val = int(cleaned)
            if b_val >= 1:
                await _set_entry_block(update, b_val)
                return
        except ValueError:
            pass
        await update.message.reply_text(
            "Invalid block number. Enter a number like 6 or press B3..B9:",
            reply_markup=_reply_keyboard(),
        )
        return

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
    elif low.startswith("entry"):
        _close_submenus()
        state.entry_menu_open = True
        state.awaiting_entry_block = True
        await update.message.reply_text(
            f"Select or type Entry Block (Current: B{state.entry_block}):",
            reply_markup=_reply_keyboard(),
        )
    elif low.startswith("blocks") or low.startswith("block") or low in ("3 blocks", "4 blocks", "blocks 3", "blocks 4", "blocks: 3", "blocks: 4"):
        if low.endswith(": 3") or low.endswith(" 3") or low.startswith("3 "):
            await _set_block_count(update, 3)
        elif low.endswith(": 4") or low.endswith(" 4") or low.startswith("4 "):
            await _set_block_count(update, 4)
        else:
            await _set_block_count(update, None)
    elif re.fullmatch(r"b\d+", low):
        await _set_entry_block(update, int(low[1:]))
    elif low == "agents":
        await cmd_agents(update, context)
    elif low.startswith("sigsrc") or low in ("mistake", "pioneer", "pioneer plus"):
        if low in ("pioneer", "pioneer plus"):
            await _set_trx_signal_source(update, "pioneer")
        elif low == "mistake":
            await _set_trx_signal_source(update, "mistake")
        else:
            next_key = "pioneer" if state.trx_signal_source == "mistake" else "mistake"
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
        state.block_wins_count = 0
        state.locked_agent_id = None
        _close_submenus()
        await update.message.reply_text(
            f"Range updated: {state.range_label} (Range L{l_min}-L{l_max} | Locked agent reset)",
            reply_markup=_reply_keyboard(),
        )
    elif low == "back":
        _close_submenus()
        state.awaiting_entry_block = False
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
            ag.reset_to_b1()
            ag.total_wins = 0
            ag.total_losses = 0
            ag.pending_issue = ""
        state.locked_agent_id = None
        state.block_index = 0
        state.current_level = 1
        state.rev_level = 1
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.pending_block_target_after_5_wins = 0
        state.block_wins_count = 0
        state.consecutive_lost_blocks = 0
        state.flip_direction_on_next_block = False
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
        await update.message.reply_text(f"All {TOTAL_AGENTS_COUNT} agents & unified block state reset to B1.", reply_markup=_reply_keyboard())
    elif low.startswith("target"):
        state.awaiting_target_amount = True
        cur_t = "OFF" if state.target_balance is None else f"{state.target_balance:,.2f}"
        await update.message.reply_text(
            f"{E_TARGET} Current Target Balance: {cur_t}\nEnter target balance amount (Example: 70000) or 'off' to disable:",
            reply_markup=_reply_keyboard(),
        )
    elif low.startswith("wingo"):
        state.active_game = "WINGO"
        await update.message.reply_text(f"Active game: WINGO 30S (Blocks: {state.real_block_count} | Entry: B{state.entry_block} | TRX paused)", reply_markup=_reply_keyboard())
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
    if kind == "win":
        state.trx_armed_by_win = True
        state.trx_has_active_signal = False
        state.trx_win_queue.put_nowait(time.time())
        return web.json_response({"ok": True, "kind": "win"})

    if kind == "loss":
        state.trx_has_active_signal = False
        state.trx_loss_queue.put_nowait(time.time())
        return web.json_response({"ok": True, "kind": "loss"})

    suffix = str(body.get("issue_suffix") or body.get("suffix") or body.get("issue") or "").strip()
    raw_side = str(body.get("side") or body.get("bet") or "").strip().upper()
    if raw_side in ("BIG", "B"):
        side = "B"
    elif raw_side in ("SMALL", "S"):
        side = "S"
    else:
        side = ""

    if not suffix or not side:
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
    return web.json_response({"ok": True, "kind": "signal", "suffix": suffix, "side": side})


async def _start_web_server() -> web.AppRunner:
    port = int(os.getenv("PORT", "10000"))
    app_web = web.Application()
    app_web.router.add_get("/", _health_handler)
    app_web.router.add_get("/health", _health_handler)
    app_web.router.add_post("/webhook/trx", _trx_signal_webhook)

    runner = web.AppRunner(app_web)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    print(f"[BOOT] Web server listening on 0.0.0.0:{port}", flush=True)
    return runner


async def _run_all() -> None:
    if not AUTO_BET_BOT_TOKEN:
        raise RuntimeError("AUTO_BET_BOT_TOKEN / BOT_TOKEN / TELEGRAM_BOT_TOKEN is not set.")

    runner = await _start_web_server()

    tg_app = (
        Application.builder()
        .token(AUTO_BET_BOT_TOKEN)
        .concurrent_updates(True)
        .build()
    )
    tg_app.add_handler(CommandHandler("start", cmd_start))
    tg_app.add_handler(CommandHandler("login", cmd_login))
    tg_app.add_handler(CommandHandler("balance", cmd_balance))
    tg_app.add_handler(CommandHandler("info", cmd_info))
    tg_app.add_handler(CommandHandler("agents", cmd_agents))
    tg_app.add_handler(CommandHandler("agent", cmd_agent))
    tg_app.add_handler(CommandHandler("real", cmd_real))
    tg_app.add_handler(CommandHandler("virtual", cmd_virtual))
    tg_app.add_handler(CommandHandler("follow", cmd_follow))
    tg_app.add_handler(CommandHandler("reverse", cmd_reverse))
    tg_app.add_handler(CommandHandler("trxsrc", cmd_trxsrc))
    tg_app.add_handler(CommandHandler("blocks", cmd_blocks))
    tg_app.add_handler(CommandHandler("on", cmd_autobet_on))
    tg_app.add_handler(CommandHandler("off", cmd_autobet_off))
    tg_app.add_handler(CallbackQueryHandler(on_callback))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))

    tasks: List[asyncio.Task[Any]] = []
    try:
        await tg_app.initialize()
        await tg_app.start()
        if tg_app.updater is not None:
            await tg_app.updater.start_polling(drop_pending_updates=True)

        if BOT_USERNAME and BOT_PASSWORD:
            ok_login, login_msg = await state.client.login(BOT_USERNAME, BOT_PASSWORD)
            print(f"[BOOT] Initial API login ok={ok_login} msg={login_msg!r}", flush=True)

        tasks.append(asyncio.create_task(_wingo_poll_loop(tg_app), name="wingo_poll_loop"))
        tasks.append(asyncio.create_task(_trx_signal_dispatcher_loop(tg_app), name="trx_dispatcher_loop"))
        tasks.append(asyncio.create_task(_telethon_listener_loop(), name="telethon_listener_loop"))

        print("[BOOT] All services started successfully.", flush=True)
        await asyncio.Event().wait()
    finally:
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if tg_app.updater is not None:
            try:
                await tg_app.updater.stop()
            except Exception:
                pass
        try:
            await tg_app.stop()
            await tg_app.shutdown()
        except Exception:
            pass
        await state.client.close()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(_run_all())
    except Exception:
        print("[FATAL_CRASH] Unhandled exception in main.py:", flush=True)
        traceback.print_exc()
        raise
