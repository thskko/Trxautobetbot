import asyncio
import logging
import math
import os
import random
import time
from typing import Dict, List, Optional, Tuple

from aiohttp import web
from telegram import BotCommand, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.error import RetryAfter, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from telegram.request import HTTPXRequest

from api_client import SixLotteryClient
from bankroll import BankrollState, GATE_WINS_REQUIRED, MIN_BET_UNIT, VIRTUAL_START_BALANCE


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("telegram.ext").setLevel(logging.WARNING)
logging.getLogger("aiohttp.access").setLevel(logging.WARNING)


# --- TRX WinGo Signal Config ---
TRX_SIGNAL_BOT_TOKEN = os.getenv(
    "SIGNAL_BOT_TOKEN",
    "9204252768:AAGVjbFfPMGM4bBhdSGrD8Kc-Aq2Ba1Vk5g",
).strip()
TRX_SIGNAL_CHANNEL_ID = int(os.getenv("SIGNAL_CHANNEL_ID", "-1005916088541"))
TRX_TYPE_ID = int(os.getenv("GAME_TYPE_ID", "30"))

# --- WinGo 30s Signal Config ---
WINGO_SIGNAL_BOT_TOKEN = (
    os.getenv("WINGO_SIGNAL_BOT_TOKEN")
    or "9233100136:AAHnGosz2h-liWeWUW1GI2F79KrsWMIfYX8"
).strip()
WINGO_SIGNAL_CHANNEL_ID = int(os.getenv("WINGO_SIGNAL_CHANNEL_ID", "-1005762378043"))
WINGO_TYPE_ID = int(os.getenv("GAME_TYPE_ID", "30"))

# --- Auto-Bet Bot Config ---
AUTOBET_BOT_TOKEN = (
    os.getenv("AUTO_BET_BOT_TOKEN")
    or os.getenv("AUTOBET_BOT_TOKEN")
    or "9000137926:AAFQi-c7aUyGn_ljfoctYtYw-7FKMwUkmcw"
).strip()
ADMIN_USER_ID = int(os.getenv("ADMIN_USER_ID", "6492719468"))
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "10.0"))
WINGO_POLL_INTERVAL = float(os.getenv("WINGO_POLL_INTERVAL", "10.0"))
PORT = int(os.getenv("PORT", "10000"))

SIGNAL_USERNAME = os.getenv("SIGNAL_USERNAME", "").strip()
SIGNAL_PASSWORD = os.getenv("SIGNAL_PASSWORD", "").strip()

AUTO_REBALANCE_PCT = 10.0

WIN_ICON = "\u2705"
LOSS_ICON = "\u274c"
PARTY_ICON = "\U0001f389"
FIRE_ICON = "\U0001f525"
BET_ICON = "\U0001f3af"
MONEY_ICON = "\U0001f4b0"
CASH_ICON = "\U0001f4b5"
BAG_ICON = "\U0001f4bc"
TROPHY_ICON = "\U0001f3c6"
CYCLE_ICON = "\U0001f504"
WAIT_ICON = "\u23f3"
PAUSE_ICON = "\u23f8"
WARN_ICON = "\u26a0\ufe0f"
CHART_ICON = "\U0001f4ca"
TREND_ICON = "\U0001f4c8"
BOT_ICON = "\U0001f916"
ANTENNA_ICON = "\U0001f4e1"
PIN_ICON = "\U0001f4cd"
BRICK_ICON = "\U0001f9f1"
GAME_ICON = "\U0001f3ae"
BULLET = "\u2022"
DASH = "\u2014"
ENDASH = "\u2013"


def _log_half_sum(x: float, y: float) -> float:
    m = x if x > y else y
    return m + math.log(0.5 * (math.exp(x - m) + math.exp(y - m)))


def _clamp_prob(p: float, eps: float = 0.04) -> float:
    if p < eps:
        return eps
    if p > 1.0 - eps:
        return 1.0 - eps
    return p


def _logit(p: float) -> float:
    pc = _clamp_prob(p)
    return math.log(pc / (1.0 - pc))


def _sigmoid(x: float) -> float:
    if x > 12.0:
        return 1.0 / (1.0 + math.exp(-12.0))
    if x < -12.0:
        return 1.0 / (1.0 + math.exp(12.0))
    return 1.0 / (1.0 + math.exp(-x))


class ContextTreeWeighting:
    def __init__(self, depth: int = 7, window: int = 120) -> None:
        self.depth = depth
        self.window = window

    def predict_prob_big(self, bits: List[int]) -> float:
        seq = bits[-self.window :]
        n = len(seq)
        if n < 3:
            return 0.5

        d = min(self.depth, n - 1)
        nodes: Dict[str, List[float]] = {}

        for t in range(d, n):
            x = seq[t]
            ctx = "".join("1" if seq[t - 1 - j] == 1 else "0" for j in range(d))
            for k in range(d, -1, -1):
                key = ctx[:k]
                node = nodes.get(key)
                if node is None:
                    a, b, log_pe = 0.0, 0.0, 0.0
                else:
                    a, b, log_pe = node[0], node[1], node[2]

                kt_p = (b + 0.5) / (a + b + 1.0) if x == 1 else (a + 0.5) / (a + b + 1.0)
                log_pe += math.log(kt_p)
                if x == 1:
                    b += 1.0
                else:
                    a += 1.0

                if k == d:
                    log_pw = log_pe
                else:
                    c0 = nodes.get(key + "0")
                    c1 = nodes.get(key + "1")
                    lp0 = c0[3] if c0 is not None else 0.0
                    lp1 = c1[3] if c1 is not None else 0.0
                    log_pw = _log_half_sum(log_pe, lp0 + lp1)

                nodes[key] = [a, b, log_pe, log_pw]

        cur_ctx = "".join("1" if seq[n - 1 - j] == 1 else "0" for j in range(d))

        def simulate_root_log_pw(hyp_x: int) -> float:
            hyp_child_pw = 0.0
            for k in range(d, -1, -1):
                key = cur_ctx[:k]
                node = nodes.get(key)
                if node is None:
                    a, b, log_pe = 0.0, 0.0, 0.0
                else:
                    a, b, log_pe = node[0], node[1], node[2]

                kt_p = (b + 0.5) / (a + b + 1.0) if hyp_x == 1 else (a + 0.5) / (a + b + 1.0)
                hyp_pe = log_pe + math.log(kt_p)

                if k == d:
                    hyp_pw = hyp_pe
                else:
                    child_bit = cur_ctx[k]
                    sib_bit = "1" if child_bit == "0" else "0"
                    sib_node = nodes.get(key + sib_bit)
                    sib_pw = sib_node[3] if sib_node is not None else 0.0
                    hyp_pw = _log_half_sum(hyp_pe, hyp_child_pw + sib_pw)

                hyp_child_pw = hyp_pw
            return hyp_child_pw

        log_r1 = simulate_root_log_pw(1)
        log_r0 = simulate_root_log_pw(0)
        return _sigmoid(log_r1 - log_r0)


class PremiumEchoStateNetwork:
    def __init__(
        self,
        reservoir_size: int = 20,
        leaking_rate: float = 0.35,
        spectral_radius: float = 0.85,
        rls_lambda: float = 0.96,
        seed: int = 42,
    ) -> None:
        self.n_res = reservoir_size
        self.n_in = 11
        self.alpha = leaking_rate
        self.rls_lambda = rls_lambda
        self.seed = seed
        self.spectral_radius = spectral_radius

        self._init_weights()
        self.reset_state()

    def _init_weights(self) -> None:
        rng = random.Random(self.seed)
        self.w_in: List[List[float]] = [
            [rng.uniform(-0.45, 0.45) for _ in range(self.n_in)]
            for _ in range(self.n_res)
        ]

        raw_w: List[List[float]] = [
            [rng.uniform(-1.0, 1.0) if rng.random() < 0.25 else 0.0 for _ in range(self.n_res)]
            for _ in range(self.n_res)
        ]
        vec = [rng.uniform(-1.0, 1.0) for _ in range(self.n_res)]
        est_sr = 1.0
        for _ in range(15):
            nxt = [sum(raw_w[i][j] * vec[j] for j in range(self.n_res)) for i in range(self.n_res)]
            norm = math.sqrt(sum(v * v for v in nxt))
            if norm < 1e-9:
                est_sr = 1.0
                break
            est_sr = norm
            vec = [v / norm for v in nxt]

        scale = self.spectral_radius / max(est_sr, 1e-6)
        self.w_res: List[List[float]] = [
            [val * scale for val in row] for row in raw_w
        ]

    def reset_state(self) -> None:
        self.state: List[float] = [0.0 for _ in range(self.n_res)]
        self.prev_norm_digits: List[float] = [0.0, 0.0, 0.0, 0.0, 0.0]
        self.has_prev: bool = False
        self.last_z: Optional[List[float]] = None

        m = self.n_res + 1
        self.w_out: List[float] = [0.0 for _ in range(m)]
        self._reset_rls_matrix()

    def _reset_rls_matrix(self) -> None:
        m = self.n_res + 1
        self.p_mat: List[List[float]] = [
            [8.0 if i == j else 0.0 for j in range(m)] for i in range(m)
        ]

    @staticmethod
    def _parse_five_digits(digit: int, premium: str) -> List[float]:
        cleaned = "".join(ch for ch in str(premium or "") if ch.isdigit())
        if not cleaned:
            cleaned = str(int(digit) % 10)
        five = cleaned[-5:].zfill(5)
        return [(int(ch) - 4.5) / 4.5 for ch in five]

    def push_observation(self, digit: int, premium: str) -> None:
        norm_d = self._parse_five_digits(digit, premium)
        if self.has_prev:
            deltas = [norm_d[i] - self.prev_norm_digits[i] for i in range(5)]
        else:
            deltas = [0.0, 0.0, 0.0, 0.0, 0.0]
            self.has_prev = True
        self.prev_norm_digits = norm_d

        u_t = norm_d + deltas + [1.0]
        prev_x = self.state
        new_x: List[float] = []
        a = self.alpha
        one_minus_a = 1.0 - a

        for i in range(self.n_res):
            in_sum = sum(self.w_in[i][j] * u_t[j] for j in range(self.n_in))
            rec_sum = sum(self.w_res[i][j] * prev_x[j] for j in range(self.n_res))
            val = math.tanh(in_sum + rec_sum)
            new_x.append(one_minus_a * prev_x[i] + a * val)

        self.state = new_x

    def predict_prob_big(self) -> float:
        z = self.state + [1.0]
        self.last_z = z
        raw_score = sum(self.w_out[i] * z[i] for i in range(len(z)))
        raw_score = max(-3.0, min(3.0, raw_score))
        return _sigmoid(1.8 * raw_score)

    def update_rls(self, actual_bit: int) -> None:
        if self.last_z is None:
            return
        z = self.last_z
        m = len(z)
        y = 1.0 if actual_bit == 1 else -1.0

        pz = [sum(self.p_mat[i][j] * z[j] for j in range(m)) for i in range(m)]
        denom = self.rls_lambda + sum(z[i] * pz[i] for i in range(m))
        if denom < 1e-9:
            self._reset_rls_matrix()
            return

        k_gain = [v / denom for v in pz]
        pred = sum(self.w_out[i] * z[i] for i in range(m))
        err = y - pred

        for i in range(m):
            self.w_out[i] = max(-4.0, min(4.0, self.w_out[i] + k_gain[i] * err))

        inv_lam = 1.0 / self.rls_lambda
        trace = 0.0
        for i in range(m):
            ki = k_gain[i]
            row = self.p_mat[i]
            for j in range(m):
                row[j] = (row[j] - ki * pz[j]) * inv_lam
            trace += row[i]

        if trace > 50_000.0 or trace <= 0.0 or math.isnan(trace):
            self._reset_rls_matrix()


class UniversalInfoCore:
    CORE_NAMES = ("ctw_fast", "ctw_deep", "esn_5d")

    def __init__(self, max_history: int = 160) -> None:
        self.max_history = max_history
        self.bits: List[int] = []
        self.digits: List[int] = []

        self.ctw_fast = ContextTreeWeighting(depth=5, window=45)
        self.ctw_deep = ContextTreeWeighting(depth=7, window=120)
        self.esn_5d = PremiumEchoStateNetwork(reservoir_size=20, seed=42)

        self.meta_weights: Dict[str, float] = {k: 1.0 / 3.0 for k in self.CORE_NAMES}
        self.last_core_probs: Dict[str, float] = {k: 0.5 for k in self.CORE_NAMES}
        self.last_fused_prob: float = 0.5
        self.last_pred_side: Optional[str] = None
        self.last_confidence: int = 50
        self.last_top_engine: str = "ctw_fast"

        self.recent_outcomes: List[bool] = []
        self.total_live_preds: int = 0
        self.total_live_wins: int = 0
        self.is_warmed_up: bool = False

    def push_result(self, digit: int, premium: str = "") -> None:
        d = int(digit) % 10
        bit = 1 if d >= 5 else 0
        self.digits.append(d)
        self.bits.append(bit)
        if len(self.bits) > self.max_history:
            self.bits.pop(0)
            self.digits.pop(0)

        self.esn_5d.push_observation(d, premium)

    def warmup(self, history_oldest_to_newest: List[Dict[str, object]]) -> None:
        self.bits.clear()
        self.digits.clear()
        self.esn_5d.reset_state()
        self.meta_weights = {k: 1.0 / 3.0 for k in self.CORE_NAMES}
        self.last_core_probs = {k: 0.5 for k in self.CORE_NAMES}

        if not history_oldest_to_newest:
            self.is_warmed_up = True
            return

        trimmed = history_oldest_to_newest[-60:]
        seed_count = min(6, len(trimmed))
        for item in trimmed[:seed_count]:
            self.push_result(int(item["number"]), str(item.get("premium", "")))

        for item in trimmed[seed_count:]:
            self.predict()
            actual_bs = str(item["bs"])
            self.update_weights(actual_bs, track_live_stats=False)
            self.push_result(int(item["number"]), str(item.get("premium", "")))

        self.is_warmed_up = True

    def predict(self) -> Tuple[str, int, str]:
        p_fast = _clamp_prob(self.ctw_fast.predict_prob_big(self.bits))
        p_deep = _clamp_prob(self.ctw_deep.predict_prob_big(self.bits))
        p_esn = _clamp_prob(self.esn_5d.predict_prob_big())

        probs = {
            "ctw_fast": p_fast,
            "ctw_deep": p_deep,
            "esn_5d": p_esn,
        }
        self.last_core_probs = probs

        total_w = sum(self.meta_weights.values()) or 1.0
        fused_logit = sum(
            (self.meta_weights[k] / total_w) * _logit(probs[k])
            for k in self.CORE_NAMES
        )
        p_final = _sigmoid(fused_logit)
        self.last_fused_prob = p_final

        top_engine = max(self.CORE_NAMES, key=lambda k: self.meta_weights[k])
        self.last_top_engine = top_engine

        side = "B" if p_final >= 0.5 else "S"
        confidence = int(round(max(p_final, 1.0 - p_final) * 100.0))
        self.last_pred_side = side
        self.last_confidence = confidence
        return side, confidence, top_engine

    def update_weights(self, actual_bs: str, track_live_stats: bool = True) -> None:
        actual_bit = 1 if actual_bs == "B" else 0
        self.esn_5d.update_rls(actual_bit)

        eta = 1.4
        share_alpha = 0.08
        unnorm: Dict[str, float] = {}
        for k in self.CORE_NAMES:
            p_b = _clamp_prob(self.last_core_probs.get(k, 0.5))
            p_actual = p_b if actual_bit == 1 else (1.0 - p_b)
            loss = -math.log(p_actual)
            unnorm[k] = self.meta_weights[k] * math.exp(-eta * loss)

        pool = sum(unnorm.values()) or 1.0
        n_cores = float(len(self.CORE_NAMES))
        for k in self.CORE_NAMES:
            norm_w = unnorm[k] / pool
            self.meta_weights[k] = (1.0 - share_alpha) * norm_w + (share_alpha / n_cores)

        if track_live_stats and self.last_pred_side is not None:
            won = (actual_bs == self.last_pred_side)
            self.total_live_preds += 1
            if won:
                self.total_live_wins += 1
            self.recent_outcomes.append(won)
            if len(self.recent_outcomes) > 50:
                self.recent_outcomes.pop(0)

    def get_winrate_compact(self) -> str:
        if not self.recent_outcomes:
            return "N/A"
        wins = sum(1 for x in self.recent_outcomes if x)
        total = len(self.recent_outcomes)
        pct = int(round((wins / total) * 100.0))
        return f"{pct}%"

    def get_core_snapshot(self) -> str:
        pf = int(round(self.last_core_probs.get("ctw_fast", 0.5) * 100))
        pd = int(round(self.last_core_probs.get("ctw_deep", 0.5) * 100))
        pe = int(round(self.last_core_probs.get("esn_5d", 0.5) * 100))
        return f"CTWf:{pf}% CTWd:{pd}% ESN:{pe}%"


class GameStreamState:
    def __init__(self, game_key: str, label: str, type_id: int, channel_id: int, period_sec: int) -> None:
        self.game_key = game_key
        self.label = label
        self.type_id = type_id
        self.channel_id = channel_id
        self.period_sec = period_sec
        self.strategy = UniversalInfoCore(max_history=160)
        self.current_side: str = "B"
        self.current_step: int = 1
        self.last_processed_issue: Optional[str] = None
        self.latest_signal: Optional[Dict[str, object]] = None
        self.signal_status: str = "Starting..."
        self.last_heartbeat: float = time.time()
        self.last_result_at: float = 0.0
        self.rate_limit_until: float = 0.0


class SharedEngine:
    def __init__(self) -> None:
        self.client = SixLotteryClient()
        self.signal_client = SixLotteryClient()
        self.bankroll = BankrollState()
        self.bankroll.recalculate_blocks(force_reset_to_block1=True)

        self.streams: Dict[str, GameStreamState] = {
            "TRX": GameStreamState("TRX", "TRX 1M", TRX_TYPE_ID, TRX_SIGNAL_CHANNEL_ID, period_sec=60),
            "WINGO": GameStreamState("WINGO", "WINGO 30S", WINGO_TYPE_ID, WINGO_SIGNAL_CHANNEL_ID, period_sec=30),
        }
        self.active_game: str = "TRX"
        self.in_range_menu: bool = False
        self.poll_lock: asyncio.Lock = asyncio.Lock()

        self.autobet_running: bool = False
        self.bet_chat_id: int = ADMIN_USER_ID
        self.pending_input: Optional[str] = None
        self.temp_username: str = ""
        self.logged_in_user: Optional[str] = None
        self.active_bet_record: Optional[Dict[str, object]] = None
        self.last_status_note: str = "Ready in VIRTUAL mode."

        self.profit_target_type: Optional[str] = None
        self.profit_target_value: float = 0.0
        self.session_start_balance: float = self.bankroll.current_balance
        self.rebalance_base_balance: float = self.bankroll.current_balance

    @property
    def active_stream(self) -> GameStreamState:
        return self.streams[self.active_game]

    def reset_rebalance_base(self) -> None:
        self.rebalance_base_balance = self.bankroll.current_balance

    def _current_base_b1(self) -> int:
        if self.bankroll.block_steps and self.bankroll.block_steps[0]:
            return int(self.bankroll.block_steps[0][0])
        return MIN_BET_UNIT

    def _required_balance_for_base_b1(self, target_b1: int) -> int:
        steps_len = max(1, (self.bankroll.entry_end - self.bankroll.entry_start) + 1)
        blocks = [
            self.bankroll._build_block_steps(target_b1, steps_len),
            self.bankroll._build_block_steps(target_b1 * 2, steps_len),
            self.bankroll._build_block_steps(target_b1 * 4, steps_len),
        ]
        return sum(sum(s) for s in blocks)

    def check_and_apply_auto_rebalance(self) -> Optional[str]:
        cur = self.bankroll.current_balance
        if cur <= 0:
            return None
        if self.bankroll.block_step_idx != 0 or self.bankroll.waiting_gate_for_next_block:
            return None

        cur_b1 = self._current_base_b1()
        next_b1 = cur_b1 + MIN_BET_UNIT
        req_for_next_b1 = self._required_balance_for_base_b1(next_b1)

        old_blocks = list(self.bankroll.blocks)
        old_b1 = cur_b1

        if cur >= req_for_next_b1:
            self.bankroll.recalculate_blocks(force_reset_to_block1=True)
            self.rebalance_base_balance = cur
            new_b1 = self._current_base_b1()
            b1_steps = "/".join(str(x) for x in self.bankroll.block_steps[0]) if self.bankroll.block_steps else ""
            if new_b1 != old_b1 or self.bankroll.blocks != old_blocks:
                return f"B1 stepped {old_b1}->{new_b1} (B1: {b1_steps})"
            return f"Blocks updated (B1: {b1_steps})"

        base = self.rebalance_base_balance
        if base > 0 and cur >= base * (1.0 + AUTO_REBALANCE_PCT / 100.0):
            self.bankroll.recalculate_blocks(force_reset_to_block1=True)
            self.rebalance_base_balance = cur
            b1_steps = "/".join(str(x) for x in self.bankroll.block_steps[0]) if self.bankroll.block_steps else ""
            if self.bankroll.blocks != old_blocks:
                return f"Blocks: {' / '.join(f'{x:,}' for x in self.bankroll.blocks)} (B1: {b1_steps})"
            return f"Base updated to {cur:,.2f} (B1: {b1_steps})"

        return None

    def get_profit_target_amount(self) -> Optional[float]:
        if not self.profit_target_type or self.profit_target_value <= 0:
            return None
        if self.profit_target_type == "percent":
            base = self.session_start_balance if self.session_start_balance > 0 else self.bankroll.current_balance
            return base * (self.profit_target_value / 100.0)
        return self.profit_target_value

    def format_target_label(self) -> str:
        if not self.profit_target_type or self.profit_target_value <= 0:
            return "Target: OFF"
        if self.profit_target_type == "percent":
            return f"Target: +{self.profit_target_value:g}%"
        return f"Target: +{self.profit_target_value:,.0f}"


engine = SharedEngine()


def last_three_digits(issue: str) -> str:
    digits_only = "".join(ch for ch in str(issue) if ch.isdigit())
    return digits_only[-3:] if len(digits_only) >= 3 else digits_only.zfill(3)


async def safe_send_message(
    bot_app: Application,
    chat_id: int,
    text: str,
    reply_markup: Optional[ReplyKeyboardMarkup] = None,
) -> bool:
    if not chat_id:
        return False
    for attempt in range(2):
        try:
            await asyncio.wait_for(
                bot_app.bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=reply_markup,
                ),
                timeout=8.0,
            )
            return True
        except RetryAfter as rf:
            wait_s = min(float(getattr(rf, "retry_after", 2.0)), 5.0)
            await asyncio.sleep(wait_s)
        except (asyncio.TimeoutError, TelegramError, Exception) as exc:
            print(f"[TG SEND] Attempt {attempt + 1} error ({chat_id}): {exc}", flush=True)
            await asyncio.sleep(0.5)
    return False


async def notify_bet_admin(autobet_app: Application, text: str, refresh_menu: bool = False) -> None:
    if not engine.bet_chat_id:
        return
    await safe_send_message(
        bot_app=autobet_app,
        chat_id=engine.bet_chat_id,
        text=text,
        reply_markup=build_reply_keyboard() if refresh_menu else None,
    )


def format_full_info() -> str:
    b = engine.bankroll
    s = engine.active_stream
    blk_idx = b.active_block_idx

    run_short = "RUN" if engine.autobet_running else "STOP"
    sig_short = "ON" if "ON" in s.signal_status else s.signal_status
    other_key = "WINGO" if engine.active_game == "TRX" else "TRX"
    other_sig = "ON" if "ON" in engine.streams[other_key].signal_status else "OFF"

    target_amt = engine.get_profit_target_amount()
    if target_amt is not None:
        if engine.profit_target_type == "percent":
            tgt_str = f"+{engine.profit_target_value:g}%"
        else:
            tgt_str = f"+{target_amt:,.0f}"
    else:
        tgt_str = "OFF"

    wr_str = s.strategy.get_winrate_compact()
    top_eng = s.strategy.last_top_engine
    core_snap = s.strategy.get_core_snapshot()
    lag_sec = int(max(0.0, time.time() - s.last_heartbeat))

    block_lines: List[str] = []
    for idx, steps in enumerate(b.block_steps):
        steps_spaced = " / ".join(f"{x:,}" for x in steps) if steps else "N/A"
        active_tag = f" {WIN_ICON} (Active)" if idx == blk_idx else ""
        block_lines.append(f"{BRICK_ICON} B{idx + 1}: {steps_spaced}{active_tag}")

    blocks_block = "\n".join(block_lines)

    return (
        f"{CHART_ICON} INFO (CTW + 5D-ESN)\n"
        f"{GAME_ICON} Game: {s.label} | {BOT_ICON} {b.mode} ({run_short}) | {ANTENNA_ICON} Sig: {sig_short} ({lag_sec}s) | {other_key}:{other_sig}\n"
        f"{TREND_ICON} WR: {wr_str} ({top_eng}) | {PIN_ICON} Rng: L{b.entry_start}{ENDASH}L{b.entry_end}\n"
        f"{BOT_ICON} Core P(B): {core_snap}\n"
        f"{MONEY_ICON} Bal: {b.current_balance:,.2f} | {CASH_ICON} P/L: {b.session_net_pnl:+,.2f} | {BET_ICON} Tgt: {tgt_str}\n\n"
        f"{blocks_block}"
    )


def build_range_keyboard() -> ReplyKeyboardMarkup:
    cur_label = f"{engine.bankroll.entry_start}-{engine.bankroll.entry_end}"
    btn_1_3 = KeyboardButton("1-3 [Active]" if cur_label == "1-3" else "1-3")
    btn_2_4 = KeyboardButton("2-4 [Active]" if cur_label == "2-4" else "2-4")
    btn_3_5 = KeyboardButton("3-5 [Active]" if cur_label == "3-5" else "3-5")
    btn_4_6 = KeyboardButton("4-6 [Active]" if cur_label == "4-6" else "4-6")
    btn_5_7 = KeyboardButton("5-7 [Active]" if cur_label == "5-7" else "5-7")

    keyboard = [
        [btn_1_3, btn_2_4, btn_3_5],
        [btn_4_6, btn_5_7, KeyboardButton("Custom Range")],
        [KeyboardButton("Back")],
    ]
    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True,
        is_persistent=False,
    )


def build_reply_keyboard() -> ReplyKeyboardMarkup:
    if engine.in_range_menu:
        return build_range_keyboard()

    b = engine.bankroll
    auth_label = "Logout" if engine.logged_in_user else "Login"
    run_label = "Stop" if engine.autobet_running else "Start"
    mode_label = "REAL" if b.mode == "VIRTUAL" else "VIRTUAL"
    trx_label = "TRX [Active]" if engine.active_game == "TRX" else "TRX"
    wingo_label = "WINGO [Active]" if engine.active_game == "WINGO" else "WINGO"
    range_label = f"Range ({b.entry_start}-{b.entry_end})"
    target_label = engine.format_target_label()

    keyboard = [
        [KeyboardButton(trx_label), KeyboardButton(wingo_label)],
        [KeyboardButton(auth_label), KeyboardButton("Balance")],
        [KeyboardButton(run_label), KeyboardButton(mode_label)],
        [KeyboardButton(range_label), KeyboardButton(target_label)],
        [KeyboardButton("Rebalance"), KeyboardButton("Reset")],
        [KeyboardButton("Info")],
    ]
    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True,
        is_persistent=False,
    )


async def send_short_reply(update: Update, msg: str, with_menu: bool = True) -> None:
    if not update.message:
        return
    if update.effective_chat:
        engine.bet_chat_id = update.effective_chat.id
    await update.message.reply_text(
        text=msg,
        reply_markup=build_reply_keyboard() if with_menu else ReplyKeyboardRemove(),
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    engine.in_range_menu = False
    await send_short_reply(update, f"Menu ready ({engine.active_stream.label}).", with_menu=True)


async def cmd_close(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    engine.in_range_menu = False
    if update.message:
        await update.message.reply_text(
            "Menu hidden.",
            reply_markup=ReplyKeyboardRemove(),
        )


def _parse_range_text(raw: str) -> Optional[Tuple[int, int]]:
    cleaned = raw.replace("[Active]", "").replace("\u2013", "-").replace(" ", "").strip()
    parts = cleaned.split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        s_lvl, e_lvl = int(parts[0]), int(parts[1])
        if 1 <= s_lvl <= e_lvl <= 20:
            return s_lvl, e_lvl
    return None


async def on_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    if update.effective_chat:
        engine.bet_chat_id = update.effective_chat.id

    text = update.message.text.strip()
    pending = engine.pending_input
    b = engine.bankroll

    if pending == "LOGIN_USER":
        engine.temp_username = text
        engine.pending_input = "LOGIN_PWD"
        await update.message.reply_text(
            f"Username: {engine.temp_username}\nPlease enter your Password:"
        )
        return

    if pending == "LOGIN_PWD":
        engine.pending_input = None
        try:
            await update.message.delete()
        except Exception:
            pass

        ok, msg = await engine.client.login(engine.temp_username, text)
        engine.temp_username = ""
        if ok:
            engine.logged_in_user = engine.client.username
            b_ok, bal, _ = await engine.client.get_balance()
            if b_ok:
                b.real_balance = bal
                if b.mode == "REAL":
                    b.recalculate_blocks(force_reset_to_block1=True)
            engine.session_start_balance = b.current_balance
            engine.reset_rebalance_base()
            engine.last_status_note = f"Logged in: {engine.logged_in_user}"
            await send_short_reply(update, f"Login successful ({engine.logged_in_user}).", with_menu=True)
        else:
            engine.last_status_note = msg
            await send_short_reply(update, msg, with_menu=True)
        return

    if pending == "CUSTOM_RANGE":
        engine.pending_input = None
        parsed = _parse_range_text(text)
        if parsed is not None:
            s_lvl, e_lvl = parsed
            b.entry_start = s_lvl
            b.entry_end = e_lvl
            b.recalculate_blocks(force_reset_to_block1=False)
            engine.in_range_menu = False
            engine.last_status_note = f"Range: Level {s_lvl}-{e_lvl}"
            await send_short_reply(update, f"Entry range set to Level {s_lvl}-{e_lvl}.", with_menu=True)
            return
        await send_short_reply(update, "Invalid format. Example: 3-5", with_menu=True)
        return

    if pending == "PROFIT_TARGET":
        engine.pending_input = None
        raw = text.replace(",", "").replace("+", "").strip().lower()
        if raw in ("0", "off", "none", "disable"):
            engine.profit_target_type = None
            engine.profit_target_value = 0.0
            engine.last_status_note = "Profit Target: OFF"
            await send_short_reply(update, "Profit Target turned OFF.", with_menu=True)
            return

        if raw.endswith("%"):
            try:
                pct = float(raw[:-1].strip())
                if pct > 0:
                    engine.profit_target_type = "percent"
                    engine.profit_target_value = pct
                    engine.session_start_balance = b.current_balance
                    amt = engine.get_profit_target_amount() or 0.0
                    engine.last_status_note = f"Profit Target: +{pct:g}%"
                    await send_short_reply(
                        update,
                        f"Profit Target set to +{pct:g}% (+{amt:,.2f}).",
                        with_menu=True,
                    )
                    return
            except ValueError:
                pass
        else:
            try:
                val = float(raw)
                if val > 0:
                    engine.profit_target_type = "fixed"
                    engine.profit_target_value = val
                    engine.last_status_note = f"Profit Target: +{val:,.0f}"
                    await send_short_reply(
                        update,
                        f"Profit Target set to +{val:,.2f}.",
                        with_menu=True,
                    )
                    return
            except ValueError:
                pass

        await send_short_reply(
            update,
            "Invalid format. Enter amount (e.g. 5000), percent (e.g. 10%), or 0 to turn OFF.",
            with_menu=True,
        )
        return

    if engine.in_range_menu:
        if text == "Back":
            engine.in_range_menu = False
            await send_short_reply(update, "Back to main menu.", with_menu=True)
            return

        if text == "Custom Range":
            engine.in_range_menu = False
            engine.pending_input = "CUSTOM_RANGE"
            await update.message.reply_text(
                "Enter Level Range (Example: 3-5):",
                reply_markup=ReplyKeyboardRemove(),
            )
            return

        parsed_preset = _parse_range_text(text)
        if parsed_preset is not None:
            s_lvl, e_lvl = parsed_preset
            b.entry_start = s_lvl
            b.entry_end = e_lvl
            b.recalculate_blocks(force_reset_to_block1=False)
            engine.in_range_menu = False
            engine.last_status_note = f"Range: Level {s_lvl}-{e_lvl}"
            await send_short_reply(update, f"Range set to Level {s_lvl}-{e_lvl}.", with_menu=True)
            return

    if text.startswith("Range"):
        engine.in_range_menu = True
        await send_short_reply(update, "Select Range:", with_menu=True)
        return

    if text == "Custom Range":
        engine.in_range_menu = False
        engine.pending_input = "CUSTOM_RANGE"
        await update.message.reply_text(
            "Enter Level Range (Example: 3-5):",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    if text.startswith("TRX"):
        engine.active_game = "TRX"
        engine.active_bet_record = None
        stream = engine.active_stream
        engine.last_status_note = f"Active game: {stream.label}"
        await send_short_reply(
            update,
            f"Switched to {stream.label} ({stream.signal_status}).",
            with_menu=True,
        )
        return

    if text.startswith("WINGO"):
        engine.active_game = "WINGO"
        engine.active_bet_record = None
        stream = engine.active_stream
        engine.last_status_note = f"Active game: {stream.label}"
        await send_short_reply(
            update,
            f"Switched to {stream.label} ({stream.signal_status}).",
            with_menu=True,
        )
        return

    if text in ("Login", "Logout"):
        if engine.logged_in_user:
            engine.logged_in_user = None
            engine.client.token = ""
            engine.autobet_running = False
            engine.active_bet_record = None
            engine.last_status_note = "Logged out."
            await send_short_reply(update, "Logged out. (Signal Bots 24/7 stay ON)", with_menu=True)
        else:
            engine.pending_input = "LOGIN_USER"
            await update.message.reply_text(
                "Enter Username / Phone (Example: 959682555335):",
                reply_markup=ReplyKeyboardRemove(),
            )
        return

    if text == "Balance":
        if b.mode == "REAL":
            ok, bal, msg = await engine.client.get_balance()
            if ok:
                b.set_balance(bal)
                b.recalculate_blocks(force_reset_to_block1=False)
                await send_short_reply(update, f"REAL Balance: {bal:,.2f}", with_menu=True)
            else:
                await send_short_reply(update, f"Balance error: {msg}", with_menu=True)
        else:
            b.recalculate_blocks(force_reset_to_block1=False)
            await send_short_reply(update, f"VIRTUAL Balance: {b.current_balance:,.2f}", with_menu=True)
        return

    if text in ("Start", "Stop"):
        if not engine.autobet_running:
            if b.mode == "REAL" and not engine.logged_in_user:
                await send_short_reply(update, "Please Login before starting REAL mode.", with_menu=True)
                return
            if b.mode == "REAL":
                ok, bal, _ = await engine.client.get_balance()
                if ok:
                    b.set_balance(bal)
            b.session_net_pnl = 0.0
            engine.session_start_balance = b.current_balance
            engine.reset_rebalance_base()
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.autobet_running = True
            engine.last_status_note = f"Auto-Bet STARTED ({engine.active_stream.label})."
            await send_short_reply(
                update,
                f"Auto-Bet STARTED [{engine.active_stream.label} | {b.mode}] | {engine.format_target_label()}.",
                with_menu=True,
            )
        else:
            engine.autobet_running = False
            engine.active_bet_record = None
            engine.last_status_note = "Auto-Bet STOPPED."
            await send_short_reply(update, "Auto-Bet STOPPED. (Signal Bots 24/7 stay ON)", with_menu=True)
        return

    if text in ("REAL", "VIRTUAL"):
        engine.autobet_running = False
        engine.active_bet_record = None
        if b.mode == "VIRTUAL":
            b.mode = "REAL"
            if engine.logged_in_user:
                ok, bal, _ = await engine.client.get_balance()
                if ok:
                    b.set_balance(bal)
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.session_start_balance = b.current_balance
            engine.reset_rebalance_base()
            engine.last_status_note = "Mode: REAL"
            await send_short_reply(update, "Switched to REAL mode.", with_menu=True)
        else:
            b.mode = "VIRTUAL"
            if b.virtual_balance <= 0:
                b.virtual_balance = VIRTUAL_START_BALANCE
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.session_start_balance = b.current_balance
            engine.reset_rebalance_base()
            engine.last_status_note = "Mode: VIRTUAL"
            await send_short_reply(update, "Switched to VIRTUAL mode (10,000,000).", with_menu=True)
        return

    if text.startswith("Target:"):
        engine.pending_input = "PROFIT_TARGET"
        await update.message.reply_text(
            "Enter Profit Target:\n"
            "- Fixed amount (Example: 5000)\n"
            "- Percentage (Example: 10%)\n"
            "- Send 0 to turn OFF",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    if text == "Rebalance":
        b.recalculate_blocks(force_reset_to_block1=False)
        engine.reset_rebalance_base()
        await send_short_reply(update, f"Rebalanced: {' / '.join(str(x) for x in b.blocks)}", with_menu=True)
        return

    if text == "Reset":
        engine.active_bet_record = None
        if b.mode == "VIRTUAL":
            b.virtual_balance = VIRTUAL_START_BALANCE
        b.session_net_pnl = 0.0
        engine.session_start_balance = b.current_balance
        engine.reset_rebalance_base()
        b.recalculate_blocks(force_reset_to_block1=True)
        await send_short_reply(update, "Reset complete.", with_menu=True)
        return

    if text == "Info":
        await send_short_reply(update, format_full_info(), with_menu=True)
        return

    await send_short_reply(update, "Menu ready.", with_menu=True)


def infer_next_issue(completed_issue: str) -> str:
    digits_only = "".join(ch for ch in str(completed_issue) if ch.isdigit())
    if digits_only:
        return str(int(digits_only) + 1)
    return str(completed_issue)


async def process_new_result(
    stream: GameStreamState,
    history: List[Dict[str, object]],
    prev_processed_issue: Optional[str],
    signal_bot_app: Application,
    autobet_app: Application,
) -> None:
    latest = history[0]
    completed_issue = str(latest["issue"])
    history_map = {str(item["issue"]): str(item["bs"]) for item in history}
    is_active_bet_game = (engine.active_game == stream.game_key)

    if stream.latest_signal is not None:
        prev_issue = str(stream.latest_signal["issue"])
        prev_side = str(stream.latest_signal["side"])
        prev_step = int(stream.latest_signal["step"])
        prev_p3 = str(stream.latest_signal["p3"])
        matched_bs = history_map.get(prev_issue)

        if matched_bs is not None:
            stream.strategy.update_weights(matched_bs, track_live_stats=True)

            if matched_bs == prev_side:
                if stream.channel_id:
                    await safe_send_message(
                        bot_app=signal_bot_app,
                        chat_id=stream.channel_id,
                        text=f"{WIN_ICON} WIN {DASH} {prev_p3} ({prev_side}{prev_step}) {PARTY_ICON}",
                    )
                if is_active_bet_game:
                    gate_msg = engine.bankroll.record_signal_win_event()
                    if gate_msg and engine.autobet_running:
                        engine.last_status_note = gate_msg
                stream.current_step = 1
            else:
                stream.current_step += 1

    if not stream.strategy.is_warmed_up:
        stream.strategy.warmup(list(reversed(history)))
    else:
        new_items: List[Dict[str, object]] = []
        for item in history:
            if str(item["issue"]) == prev_processed_issue:
                break
            new_items.append(item)
        for item in reversed(new_items):
            stream.strategy.push_result(int(item["number"]), str(item.get("premium", "")))

    await asyncio.sleep(0)

    if is_active_bet_game and engine.autobet_running and engine.active_bet_record:
        bet_issue = str(engine.active_bet_record["issue"])
        bet_result_bs = history_map.get(bet_issue)
        if bet_result_bs is not None:
            bet_side = str(engine.active_bet_record["side"])
            bet_amt = int(engine.active_bet_record["amount"])
            bet_p3 = last_three_digits(bet_issue)
            won = (bet_result_bs == bet_side)

            prev_pnl = engine.bankroll.session_net_pnl
            outcome_note = engine.bankroll.record_bet_outcome(won=won, bet_amount=bet_amt)
            bet_pnl = engine.bankroll.session_net_pnl - prev_pnl
            engine.last_status_note = f"[{stream.label} {bet_p3}] {outcome_note}"
            engine.active_bet_record = None

            res_icon = WIN_ICON if won else LOSS_ICON
            res_word = "WIN" if won else "LOSS"
            await notify_bet_admin(
                autobet_app,
                f"{res_icon} {res_word} [{stream.label} | {engine.bankroll.mode}] {BULLET} {bet_p3} (Result: {bet_result_bs}) | {bet_pnl:+,.2f}\n"
                f"{BAG_ICON} Bal: {engine.bankroll.current_balance:,.2f} | Net P/L: {engine.bankroll.session_net_pnl:+,.2f}",
            )

            if won:
                rebal_msg = engine.check_and_apply_auto_rebalance()
                if rebal_msg:
                    engine.last_status_note = f"Auto-Rebalanced: {rebal_msg}"
                    await notify_bet_admin(
                        autobet_app,
                        f"{CYCLE_ICON} AUTO-REBALANCE [{engine.bankroll.mode}]\n"
                        f"{BAG_ICON} Bal: {engine.bankroll.current_balance:,.2f} | {rebal_msg}",
                    )

            target_amt = engine.get_profit_target_amount()
            if target_amt is not None and engine.bankroll.session_net_pnl >= target_amt:
                engine.autobet_running = False
                engine.active_bet_record = None
                engine.last_status_note = f"Profit Target Reached (+{engine.bankroll.session_net_pnl:,.2f}). STOPPED."
                await notify_bet_admin(
                    autobet_app,
                    f"{TROPHY_ICON} PROFIT TARGET REACHED [{engine.bankroll.mode}] {PARTY_ICON}\n"
                    f"{MONEY_ICON} Net P/L: {engine.bankroll.session_net_pnl:+,.2f} (Target: +{target_amt:,.2f})\n"
                    f"{BAG_ICON} Balance: {engine.bankroll.current_balance:,.2f} | Auto-Bet: STOPPED",
                    refresh_menu=True,
                )

    next_side, confidence, top_engine = stream.strategy.predict()
    stream.current_side = next_side

    target_issue = infer_next_issue(completed_issue)
    target_p3 = last_three_digits(target_issue)
    code = f"{stream.current_side}{stream.current_step}"
    stream.latest_signal = {
        "issue": target_issue,
        "p3": target_p3,
        "side": stream.current_side,
        "step": stream.current_step,
        "code": code,
        "confidence": confidence,
        "top_engine": top_engine,
    }

    fire_badge = f" {FIRE_ICON}" if confidence >= 60 else ""
    if stream.channel_id:
        await safe_send_message(
            bot_app=signal_bot_app,
            chat_id=stream.channel_id,
            text=f"{target_p3} {DASH} {code}{fire_badge}",
        )

    if is_active_bet_game and engine.autobet_running:
        amt, reason = engine.bankroll.get_bet_amount_for_signal_level(stream.current_step)
        if amt is not None:
            side_word = "BIG" if stream.current_side == "B" else "SMALL"
            blk_num = engine.bankroll.active_block_idx + 1

            if engine.bankroll.mode == "REAL":
                ok, resp_msg = await engine.client.place_bet(
                    type_id=stream.type_id,
                    issue_number=target_issue,
                    side=stream.current_side,
                    amount=amt,
                    mode="REAL",
                )
                if ok:
                    engine.active_bet_record = {
                        "issue": target_issue,
                        "side": stream.current_side,
                        "amount": amt,
                        "step": stream.current_step,
                        "game": stream.game_key,
                    }
                    engine.last_status_note = f"REAL Bet {stream.current_side} {amt:,} on {stream.label} {target_p3} (L{stream.current_step})"
                    await notify_bet_admin(
                        autobet_app,
                        f"{BET_ICON} BET [{stream.label} | REAL] {BULLET} {target_p3} {DASH} {side_word} (L{stream.current_step})\n"
                        f"{MONEY_ICON} Amount: {amt:,} | Block {blk_num}",
                    )
                else:
                    engine.last_status_note = f"Bet API error: {resp_msg}"
                    await notify_bet_admin(
                        autobet_app,
                        f"{WARN_ICON} BET FAILED [{stream.label} | REAL] {BULLET} {target_p3} (L{stream.current_step}) | Error: {resp_msg}",
                    )
            else:
                engine.active_bet_record = {
                    "issue": target_issue,
                    "side": stream.current_side,
                    "amount": amt,
                    "step": stream.current_step,
                    "game": stream.game_key,
                }
                engine.last_status_note = f"VIRTUAL Bet {stream.current_side} {amt:,} on {stream.label} {target_p3} (L{stream.current_step})"
                await notify_bet_admin(
                    autobet_app,
                    f"{BET_ICON} BET [{stream.label} | VIRTUAL] {BULLET} {target_p3} {DASH} {side_word} (L{stream.current_step})\n"
                    f"{MONEY_ICON} Amount: {amt:,} | Block {blk_num}",
                )
        else:
            engine.last_status_note = f"{stream.label} {target_p3} L{stream.current_step}: {reason}"
            if engine.bankroll.waiting_gate_for_next_block:
                await notify_bet_admin(
                    autobet_app,
                    f"{PAUSE_ICON} [{stream.label} | {engine.bankroll.mode}] {BULLET} {target_p3} {DASH} Gate Waiting ({engine.bankroll.signal_wins_collected}/{GATE_WINS_REQUIRED} Wins)",
                )
            else:
                await notify_bet_admin(
                    autobet_app,
                    f"{WAIT_ICON} [{stream.label} | {engine.bankroll.mode}] {BULLET} {target_p3} {DASH} L{stream.current_step} ({stream.current_side}) | Skip ({reason})",
                )


def _compute_smart_sleep(stream: GameStreamState, base_interval: float) -> float:
    now = time.time()
    if stream.rate_limit_until > now:
        return max(5.0, stream.rate_limit_until - now)

    if stream.last_result_at <= 0:
        return max(8.0, base_interval)

    elapsed = now - stream.last_result_at
    rem = stream.period_sec - elapsed
    if rem > 10.0:
        return min(12.0, max(7.0, rem - 5.0))
    return max(6.0, base_interval)


async def poll_game_loop(
    game_key: str,
    interval: float,
    signal_bot_app: Application,
    autobet_app: Application,
) -> None:
    stream = engine.streams[game_key]
    if game_key == "WINGO":
        await asyncio.sleep(3.0)

    print(f"[{stream.label}] Poll loop started (interval={interval}s).", flush=True)
    while True:
        stream.last_heartbeat = time.time()
        try:
            async def _tick() -> None:
                now = time.time()
                if stream.rate_limit_until > now:
                    return

                async with engine.poll_lock:
                    if SIGNAL_USERNAME and SIGNAL_PASSWORD:
                        token_expiring = (
                            not engine.signal_client.token
                            or (
                                engine.signal_client.token_expires_at > 0.0
                                and time.time() >= engine.signal_client.token_expires_at - 60.0
                            )
                        )
                        if token_expiring:
                            try:
                                ok = await asyncio.wait_for(
                                    engine.signal_client.ensure_authenticated(force=True),
                                    timeout=6.0,
                                )
                            except asyncio.TimeoutError:
                                ok = False
                                print(f"[{stream.label}] Auth timed out; continuing.", flush=True)
                            if not ok and "429" in str(engine.signal_client.last_error):
                                stream.rate_limit_until = time.time() + 25.0
                                stream.signal_status = "429 Cooldown (25s)"
                                return

                    fetch_size = 60 if not stream.strategy.is_warmed_up else 10
                    _, history, _ = await engine.signal_client.get_history(
                        type_id=stream.type_id,
                        page_no=1,
                        page_size=fetch_size,
                    )
                    await asyncio.sleep(0.5)

                if history:
                    stream.signal_status = "24/7 ON"
                    completed_issue = str(history[0]["issue"])
                    if completed_issue and completed_issue != stream.last_processed_issue:
                        prev_issue = stream.last_processed_issue
                        stream.last_processed_issue = completed_issue
                        stream.last_result_at = time.time()
                        await process_new_result(
                            stream=stream,
                            history=history,
                            prev_processed_issue=prev_issue,
                            signal_bot_app=signal_bot_app,
                            autobet_app=autobet_app,
                        )
                elif "429" in str(engine.signal_client.last_error):
                    stream.rate_limit_until = time.time() + 25.0
                    stream.signal_status = "429 Cooldown (25s)"
                elif engine.signal_client.last_error:
                    stream.signal_status = f"Poll Warning: {engine.signal_client.last_error}"

            await asyncio.wait_for(_tick(), timeout=12.0)
        except asyncio.TimeoutError:
            stream.signal_status = "Poll Timeout (Recovered)"
            await engine.signal_client.close()
            print(f"[{stream.label}] Tick timeout > 12s; session reset.", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            stream.signal_status = f"Poll Error: {exc}"
            print(f"[{stream.label}] Poll exception: {exc}", flush=True)

        stream.last_heartbeat = time.time()
        sleep_sec = _compute_smart_sleep(stream, interval)
        await asyncio.sleep(sleep_sec)


async def watchdog_loop(
    tasks: Dict[str, asyncio.Task],
    trx_signal_app: Application,
    wingo_signal_app: Optional[Application],
    autobet_app: Application,
) -> None:
    while True:
        await asyncio.sleep(15.0)
        now = time.time()

        trx_task = tasks.get("TRX")
        trx_st = engine.streams["TRX"]
        if trx_task is None or trx_task.done() or (now - trx_st.last_heartbeat > 60.0):
            if trx_task and not trx_task.done():
                trx_task.cancel()
            await engine.signal_client.close()
            trx_st.last_heartbeat = now
            tasks["TRX"] = asyncio.create_task(
                poll_game_loop("TRX", POLL_INTERVAL, trx_signal_app, autobet_app)
            )
            print("[WATCHDOG] Restarted TRX polling loop.", flush=True)

        if wingo_signal_app is not None:
            w_task = tasks.get("WINGO")
            w_st = engine.streams["WINGO"]
            if w_task is None or w_task.done() or (now - w_st.last_heartbeat > 60.0):
                if w_task and not w_task.done():
                    w_task.cancel()
                await engine.signal_client.close()
                w_st.last_heartbeat = now
                tasks["WINGO"] = asyncio.create_task(
                    poll_game_loop("WINGO", WINGO_POLL_INTERVAL, wingo_signal_app, autobet_app)
                )
                print("[WATCHDOG] Restarted WINGO polling loop.", flush=True)


async def health_handler(request: web.Request) -> web.Response:
    trx_age = int(time.time() - engine.streams["TRX"].last_heartbeat)
    wingo_age = int(time.time() - engine.streams["WINGO"].last_heartbeat)
    return web.Response(text=f"OK | TRX_age={trx_age}s | WINGO_age={wingo_age}s")


async def start_web_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", health_handler)
    app.router.add_get("/health", health_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    return runner


def build_bot_app(token: str) -> Application:
    req = HTTPXRequest(
        connection_pool_size=8,
        connect_timeout=10.0,
        read_timeout=20.0,
        write_timeout=10.0,
        pool_timeout=20.0,
    )
    return (
        Application.builder()
        .token(token)
        .request(req)
        .get_updates_request(req)
        .build()
    )


async def run_all_bots() -> None:
    print("[BOOT] Starting web server...", flush=True)
    web_runner = await start_web_server()
    print(f"[BOOT] Web server listening on port {PORT}.", flush=True)

    init_status = "24/7 ON (Public History)"
    if SIGNAL_USERNAME and SIGNAL_PASSWORD:
        engine.signal_client.set_credentials(SIGNAL_USERNAME, SIGNAL_PASSWORD)
        print("[BOOT] Attempting initial API login...", flush=True)
        try:
            ok, msg = await asyncio.wait_for(
                engine.signal_client.login(SIGNAL_USERNAME, SIGNAL_PASSWORD),
                timeout=6.0,
            )
            init_status = "24/7 ON (Auto-Auth)" if ok else f"Auth Warning: {msg}"
            print(f"[BOOT] Initial login result: ok={ok} msg={msg!r}", flush=True)
        except asyncio.TimeoutError:
            init_status = "24/7 ON (Public Fallback)"
            print("[BOOT] Initial login timed out; continuing to bots.", flush=True)
        except Exception as exc:
            init_status = "24/7 ON (Public Fallback)"
            print(f"[BOOT] Initial login error: {exc}", flush=True)

    for st in engine.streams.values():
        st.signal_status = init_status

    print("[BOOT] Building Telegram bot apps...", flush=True)
    trx_signal_app = build_bot_app(TRX_SIGNAL_BOT_TOKEN)
    wingo_signal_app = build_bot_app(WINGO_SIGNAL_BOT_TOKEN) if WINGO_SIGNAL_BOT_TOKEN else None
    autobet_app = build_bot_app(AUTOBET_BOT_TOKEN)

    autobet_app.add_handler(CommandHandler("start", cmd_menu))
    autobet_app.add_handler(CommandHandler("menu", cmd_menu))
    autobet_app.add_handler(CommandHandler("close", cmd_close))
    autobet_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_input))

    await trx_signal_app.initialize()
    if wingo_signal_app:
        await wingo_signal_app.initialize()
    else:
        engine.streams["WINGO"].signal_status = "Set WINGO_SIGNAL_BOT_TOKEN in Env"
    await autobet_app.initialize()
    print("[BOOT] Telegram bot apps initialized.", flush=True)

    try:
        await asyncio.wait_for(
            autobet_app.bot.set_my_commands([
                BotCommand("start", "Open the menu"),
                BotCommand("menu", "Show menu keyboard"),
                BotCommand("close", "Hide menu keyboard"),
            ]),
            timeout=6.0,
        )
    except Exception as exc:
        print(f"[BOOT] set_my_commands skipped: {exc}", flush=True)

    await trx_signal_app.start()
    if wingo_signal_app:
        await wingo_signal_app.start()
    await autobet_app.start()

    if autobet_app.updater:
        await autobet_app.updater.start_polling(drop_pending_updates=True)
    print("[BOOT] Bots started and polling Telegram updates.", flush=True)

    tasks: Dict[str, asyncio.Task] = {
        "TRX": asyncio.create_task(poll_game_loop("TRX", POLL_INTERVAL, trx_signal_app, autobet_app)),
    }
    if wingo_signal_app:
        tasks["WINGO"] = asyncio.create_task(
            poll_game_loop("WINGO", WINGO_POLL_INTERVAL, wingo_signal_app, autobet_app)
        )

    wd_task = asyncio.create_task(
        watchdog_loop(tasks, trx_signal_app, wingo_signal_app, autobet_app)
    )

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        wd_task.cancel()
        for t in tasks.values():
            t.cancel()
        if autobet_app.updater:
            await autobet_app.updater.stop()
        await autobet_app.stop()
        if wingo_signal_app:
            await wingo_signal_app.stop()
        await trx_signal_app.stop()
        await autobet_app.shutdown()
        if wingo_signal_app:
            await wingo_signal_app.shutdown()
        await trx_signal_app.shutdown()
        await engine.client.close()
        await engine.signal_client.close()
        await web_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(run_all_bots())
