import asyncio
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from aiohttp import web
from telegram import (
    Bot,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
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
WINGO_POLL_INTERVAL = float(os.getenv("WINGO_POLL_INTERVAL", os.getenv("POLL_INTERVAL", "1.5")))
TRX_POLL_INTERVAL = float(os.getenv("TRX_POLL_INTERVAL", "15.0"))
ENABLE_TRX_LOOP = os.getenv("ENABLE_TRX_LOOP", "0").strip().lower() in ("1", "true", "yes", "on")
BALANCE_CACHE_TTL = float(os.getenv("BALANCE_CACHE_TTL", "45.0"))

DEFAULT_BLOCK_STEPS: List[List[int]] = [
    [100, 200, 400],
    [200, 400, 800],
    [400, 800, 1600],
]
RANGE_OPTIONS: Dict[str, Tuple[int, int]] = {
    "1-3": (1, 3),
    "2-4": (2, 4),
    "3-5": (3, 5),
    "4-6": (4, 6),
    "5-7": (5, 7),
}
REQUIRED_WINS_TO_ADVANCE_OR_RESET = 5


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


def _compute_block_steps_from_balance(balance: float) -> List[List[int]]:
    if balance < 300:
        return [row[:] for row in DEFAULT_BLOCK_STEPS]

    total_units = int(balance // 100)
    usable_units = max(7, total_units - (1 if total_units >= 10 else 0))
    k = max(1, usable_units // 49)

    block_weights = [1, 2, 4]
    step_mults = [1, 2, 4]
    result: List[List[int]] = []
    for bw in block_weights:
        base_unit = bw * k
        row = [max(100, int(base_unit * m * 100)) for m in step_mults]
        result.append(row)
    return result


class BotState:
    def __init__(self) -> None:
        self.client = SixLotteryClient()
        self.poll_lock = asyncio.Lock()

        self.active_game: str = "WINGO"
        self.signal_on: bool = True
        self.auto_bet_on: bool = False
        self.mode: str = "VIRTUAL"
        self.mode_menu_open: bool = False
        self.range_menu_open: bool = False

        self.virtual_balance: float = 10_000_000.0
        self.real_balance: float = 0.0
        self.cached_real_balance: Optional[float] = None
        self.cached_real_balance_at: float = 0.0
        self.last_rebalance_balance: float = 10_000_000.0

        self.net_pnl: float = 0.0
        self.target_pnl: Optional[float] = None

        self.range_label: str = "2-4"
        self.level_min: int = 2
        self.level_max: int = 4
        self.current_level: int = 1
        self.block_index: int = 0
        self.block_steps: List[List[int]] = [row[:] for row in DEFAULT_BLOCK_STEPS]

        self.waiting_for_5_wins: bool = False
        self.signal_win_streak: int = 0
        self.pending_block_target_after_5_wins: int = 1

        self.block_wins_count: int = 0

        self.last_seen_issue: str = ""
        self.last_sent_signal_issue: str = ""
        self.pending_bet: Optional[Dict[str, Any]] = None
        self.pending_signal: Optional[Dict[str, Any]] = None
        self.wins: int = 0
        self.losses: int = 0

        self.awaiting_username: bool = False
        self.awaiting_password: bool = False
        self.temp_username: str = ""
        self.chat_ids: set[int] = set()

        self.rate_limit_until: float = 0.0
        self.last_poll_at: float = 0.0

    def active_balance(self) -> float:
        return self.real_balance if self.mode == "REAL" else self.virtual_balance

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
        bs_list = [str(x.get("bs", "")).upper() for x in items if str(x.get("bs", "")).upper() in ("B", "S")]
        recent = list(reversed(bs_list[:20])) if len(bs_list) >= 2 else bs_list
        b_cnt = sum(1 for x in recent if x == "B")
        s_cnt = sum(1 for x in recent if x == "S")
        tot = max(1, b_cnt + s_cnt)

        p_b = int(round((b_cnt / tot) * 100))
        if not recent:
            side = "B"
        elif recent[-1] == "B" and len(recent) >= 2 and recent[-2] == "B":
            side = "S"
        elif recent[-1] == "S" and len(recent) >= 2 and recent[-2] == "S":
            side = "B"
        else:
            side = "B" if b_cnt >= s_cnt else "S"

        wr = max(50, min(85, int(round((max(b_cnt, s_cnt) / tot) * 100))))
        ctwf = max(50, min(95, p_b if side == "B" else 100 - p_b))
        ctwd = max(50, min(95, 54 + ((b_cnt - s_cnt) % 10)))
        esn = max(55, min(95, 79))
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

    trx_btn = "TRX [Active]" if ENABLE_TRX_LOOP else "TRX"
    wingo_btn = "WINGO [Active]" if state.active_game == "WINGO" else "WINGO"
    tgt_btn = "Target: OFF" if state.target_pnl is None else f"Target: {state.target_pnl:+.0f}"
    return ReplyKeyboardMarkup(
        [
            [trx_btn, wingo_btn, "Info"],
            ["Start", "Stop", "Mode"],
            ["Range", tgt_btn],
            ["Login", "Balance", "Rebalance", "Reset"],
        ],
        resize_keyboard=True,
    )


async def _send_bet_log(app: Application, text: str) -> None:
    targets = set(state.chat_ids)
    if ADMIN_USER_ID is not None:
        targets.add(ADMIN_USER_ID)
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


def _apply_rebalance_for_balance(bal: float) -> str:
    state.block_steps = _compute_block_steps_from_balance(bal)
    state.last_rebalance_balance = bal
    b1, b2, b3 = state.block_steps
    return (
        f"Bal: {bal:,.2f} (10% Next: {bal * 1.10:,.2f})\n"
        f"B1: {b1[0]:,} / {b1[1]:,} / {b1[2]:,}\n"
        f"B2: {b2[0]:,} / {b2[1]:,} / {b2[2]:,}\n"
        f"B3: {b3[0]:,} / {b3[1]:,} / {b3[2]:,}"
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
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.block_wins_count = 0

    details = _apply_rebalance_for_balance(bal)
    return True, f"Rebalanced ({state.mode}) -> B{state.block_index + 1} / L{state.current_level}\n{details}"


async def _check_auto_rebalance_10pct(app: Application) -> None:
    if state.waiting_for_5_wins:
        return
    bal = state.active_balance()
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
    trx_str = "ON" if ENABLE_TRX_LOOP else "OFF"
    bal_val = state.active_balance()
    tgt_str = "OFF" if state.target_pnl is None else f"{state.target_pnl:+.2f}"

    b1, b2, b3 = state.block_steps
    b1_mark = f" {E_WIN} (Active)" if state.block_index == 0 else ""
    b2_mark = f" {E_WIN} (Active)" if state.block_index == 1 else ""
    b3_mark = f" {E_WIN} (Active)" if state.block_index == 2 else ""

    tot_games = state.wins + state.losses
    wr = int(round((state.wins / tot_games) * 100)) if tot_games > 0 else 62

    if state.waiting_for_5_wins:
        status_line = f"{E_WAIT} Wait 5 Sig Wins: {state.signal_win_streak}/5 -> Next B{state.pending_block_target_after_5_wins + 1}\n"
    elif state.block_index > 0:
        status_line = f"{E_PIN} B{state.block_index + 1} Wins to B1: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}\n"
    else:
        status_line = ""

    return (
        f"{E_INFO} INFO (CTW + 5D-ESN)\n"
        f"{E_GAME} Game: WINGO 30S | {E_ROBOT} {mode_str} | {E_SIGNAL} Sig: {sig_str} | TRX:{trx_str}\n"
        f"{E_CHART} WR: {wr}% | {E_PIN} L{state.current_level} | Range: {state.range_label} | B{state.block_index + 1}\n"
        f"{status_line}"
        f"{E_MONEY} Bal: {bal_val:,.2f} | {E_CASH} P/L: {state.net_pnl:+.2f} | {E_TARGET} Tgt: {tgt_str}\n\n"
        f"{E_BRICK} B1: {b1[0]:,} / {b1[1]:,} / {b1[2]:,}{b1_mark}\n"
        f"{E_BRICK} B2: {b2[0]:,} / {b2[1]:,} / {b2[2]:,}{b2_mark}\n"
        f"{E_BRICK} B3: {b3[0]:,} / {b3[1]:,} / {b3[2]:,}{b3_mark}"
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
            tag = f"{sig_side}{sig_lvl}"
            sig_won = (sig_side == latest_bs)

            print(
                f"[SIG_DEBUG] settle issue={latest_issue}({short_issue}) result={latest_bs} pred={tag} won={sig_won}",
                flush=True,
            )

            if sig_won:
                await _send_signal_channel(app, f"{E_WIN} WIN \u2014 {short_issue} ({tag}) {E_CELEB}")
                state.current_level = 1

                if state.waiting_for_5_wins:
                    state.signal_win_streak += 1
                    if state.signal_win_streak >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
                        target_b = min(2, state.pending_block_target_after_5_wins)
                        state.block_index = target_b
                        state.waiting_for_5_wins = False
                        state.signal_win_streak = 0
                        state.block_wins_count = 0
                        await _send_bet_log(
                            app,
                            f"{E_WIN} 5 Signal Wins reached! Advancing to B{state.block_index + 1} (Range {state.range_label}).",
                        )
                    else:
                        await _send_bet_log(
                            app,
                            f"{E_WAIT} Signal Win {state.signal_win_streak}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET} (Waiting for B{state.pending_block_target_after_5_wins + 1}).",
                        )
            else:
                next_lvl = max(1, sig_lvl + 1)
                state.current_level = next_lvl
                if not state.waiting_for_5_wins and sig_lvl >= state.level_max:
                    state.waiting_for_5_wins = True
                    state.signal_win_streak = 0
                    state.pending_block_target_after_5_wins = min(2, state.block_index + 1)
                    await _send_bet_log(
                        app,
                        f"{E_WARN} Range {state.range_label} max (L{state.level_max}) lost on B{state.block_index + 1}. "
                        f"Pausing bet & waiting for {REQUIRED_WINS_TO_ADVANCE_OR_RESET} signal wins -> B{state.pending_block_target_after_5_wins + 1}.",
                    )

    pending = state.pending_bet
    if pending:
        p_bet_issue = str(pending.get("issue", ""))
        if _issue_matches(p_bet_issue, latest_issue):
            state.pending_bet = None
            side = str(pending["side"]).upper()
            amt = float(pending["amount"])
            mode = pending["mode"]
            won = (side == latest_bs)

            print(
                f"[BET_DEBUG] settle issue={latest_issue}({short_issue}) result={latest_bs} side={side} amt={amt} won={won}",
                flush=True,
            )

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

                extra_note = ""
                if state.block_index > 0:
                    state.block_wins_count += 1
                    if state.block_wins_count >= REQUIRED_WINS_TO_ADVANCE_OR_RESET:
                        prev_b = state.block_index + 1
                        state.block_index = 0
                        state.block_wins_count = 0
                        extra_note = f"\n{E_WIN} 5 Wins on B{prev_b} completed -> Returned to B1!"
                    else:
                        extra_note = f"\n{E_PIN} B{state.block_index + 1} Win progress: {state.block_wins_count}/{REQUIRED_WINS_TO_ADVANCE_OR_RESET}"

                await _send_bet_log(
                    app,
                    f"{E_WIN} WIN [WINGO 30S | {mode}] \u2022 {short_issue} (Result: {latest_bs}) | +{payout:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}{extra_note}",
                )
            else:
                state.net_pnl = round(state.net_pnl - amt, 2)
                state.losses += 1
                await _send_bet_log(
                    app,
                    f"{E_LOSS} LOSS [WINGO 30S | {mode}] \u2022 {short_issue} (Result: {latest_bs}) | -{amt:.2f}\n"
                    f"{E_BRIEFCASE} Bal: {(state.real_balance if mode == 'REAL' else state.virtual_balance):,.2f} | Net P/L: {state.net_pnl:+.2f}",
                )

    if sig_won is True:
        await _check_auto_rebalance_10pct(app)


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

    # 1) Settle pending signal / bet first so level & block are up-to-date before placing next bet
    await _settle_pending_if_resolved(app, latest_issue, latest_bs)

    side, _, _, _, _ = state.predict_side(items)
    side_word = "BIG" if side == "B" else "SMALL"
    next_issue = str(int(latest_issue) + 1) if latest_issue.isdigit() else latest_issue
    short_next = next_issue[-3:]

    lvl = state.current_level
    blk = state.block_index + 1

    print(
        f"[NEW_ISSUE] latest={latest_issue}({latest_bs}) -> next={next_issue}({short_next}) pred={side}{lvl} blk=B{blk}",
        flush=True,
    )

    target_reached = (
        state.target_pnl is not None
        and state.net_pnl >= state.target_pnl
        and state.auto_bet_on
    )
    if target_reached:
        state.auto_bet_on = False

    should_bet = (
        state.auto_bet_on
        and not target_reached
        and not state.waiting_for_5_wins
        and (state.level_min <= lvl <= state.level_max)
    )

    amt = state.step_amount_for_level(lvl) if should_bet else 0
    insufficient_virtual = should_bet and state.mode == "VIRTUAL" and state.virtual_balance < amt
    if insufficient_virtual:
        state.auto_bet_on = False
        should_bet = False

    # 2) Send REAL bet IMMEDIATELY before any Telegram message sends
    real_bet_result: Optional[Tuple[bool, Any]] = None
    if should_bet and state.mode == "REAL":
        real_bet_result = await state.client.place_bet(
            type_id=WINGO_TYPE_ID,
            issue_number=next_issue,
            side=side,
            amount=amt,
            mode="REAL",
        )
        ok_bet, bet_msg = real_bet_result
        if ok_bet:
            state.real_balance = round(max(0.0, state.real_balance - amt), 2)
            if state.cached_real_balance is not None:
                state.cached_real_balance = state.real_balance
            state.pending_bet = {
                "issue": next_issue,
                "side": side,
                "amount": amt,
                "mode": "REAL",
                "level": lvl,
            }
        elif "settled" in str(bet_msg).lower():
            print(f"[BET_SKIP_SETTLED] issue={next_issue} msg={bet_msg}", flush=True)

    elif should_bet and state.mode == "VIRTUAL":
        state.virtual_balance = round(state.virtual_balance - amt, 2)
        state.pending_bet = {
            "issue": next_issue,
            "side": side,
            "amount": amt,
            "mode": "VIRTUAL",
            "level": lvl,
        }

    # 3) Send signal channel & Telegram notifications AFTER bet request has been sent
    if state.signal_on and next_issue != state.last_sent_signal_issue:
        state.last_sent_signal_issue = next_issue
        state.pending_signal = {
            "issue": next_issue,
            "side": side,
            "level": lvl,
        }
        await _send_signal_channel(app, f"{short_next} \u2014 {side}{lvl}")

    if target_reached:
        await _send_bet_log(app, f"{E_TARGET} Target reached ({state.net_pnl:+.2f}). Auto-Bet stopped.")
        return

    if insufficient_virtual:
        await _send_bet_log(app, f"{E_WARN} VIRTUAL balance insufficient. Auto-Bet stopped.")
        return

    if state.auto_bet_on and not state.waiting_for_5_wins and (lvl < state.level_min or lvl > state.level_max):
        await _send_bet_log(
            app,
            f"{E_WAIT} [WINGO 30S | {state.mode}] \u2022 {short_next} \u2014 L{lvl} ({side}) | Outside Range {state.range_label}",
        )
        return

    if not should_bet:
        return

    if state.mode == "VIRTUAL":
        await _send_bet_log(
            app,
            f"{E_TARGET} BET [WINGO 30S | VIRTUAL] \u2022 {short_next} \u2014 {side_word} (L{lvl} | Range {state.range_label})\n"
            f"{E_MONEY} Amount: {amt:,} | Block {blk}",
        )
    elif real_bet_result is not None:
        ok_bet, bet_msg = real_bet_result
        if ok_bet:
            await _send_bet_log(
                app,
                f"{E_TARGET} BET [WINGO 30S | REAL] \u2022 {short_next} \u2014 {side_word} (L{lvl} | Range {state.range_label})\n"
                f"{E_MONEY} Amount: {amt:,} | Block {blk}",
            )
        else:
            await _send_bet_log(
                app,
                f"{E_WARN} BET FAILED [WINGO 30S | REAL] \u2022 {short_next} (L{lvl}) | Error: {bet_msg}",
            )


async def _wingo_poll_loop(app: Application) -> None:
    print(f"[WINGO 30S] Poll loop started (interval={WINGO_POLL_INTERVAL}s).", flush=True)
    while True:
        try:
            now = time.time()
            if now < state.rate_limit_until:
                await asyncio.sleep(min(1.5, state.rate_limit_until - now))
                continue

            async with state.poll_lock:
                state.last_poll_at = time.time()
                ok, items, err = await state.client.get_history(
                    type_id=WINGO_TYPE_ID,
                    page_no=1,
                    page_size=10,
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


async def _trx_poll_loop() -> None:
    if not ENABLE_TRX_LOOP:
        print("[TRX 1M] Poll loop disabled (TRX stopped).", flush=True)
        return
    print(f"[TRX 1M] Poll loop started (interval={TRX_POLL_INTERVAL}s).", flush=True)
    while True:
        try:
            async with state.poll_lock:
                await state.client.get_history(type_id=TRX_TYPE_ID, page_no=1, page_size=10)
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(TRX_POLL_INTERVAL)


# --- Telegram Handlers ---

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    if update.message:
        await update.message.reply_text(
            f"{E_ROBOT} WINGO 30S Bot Ready (Signals -> Signal Channel, Bets -> Bet Bot).",
            reply_markup=_reply_keyboard(),
        )


async def cmd_login(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    _close_submenus()
    state.awaiting_username = True
    state.awaiting_password = False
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
        await update.message.reply_text(
            f"VIRTUAL Balance: {state.virtual_balance:,.2f}",
            reply_markup=_reply_keyboard(),
        )
        return

    ok, bal, note = await _fetch_real_balance_cached(force=False)
    if ok:
        suffix = f" ({note})" if note else ""
        await update.message.reply_text(
            f"REAL Balance: {bal:,.2f}{suffix}",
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
    _close_submenus()
    if update.message:
        await update.message.reply_text("Switched to REAL mode.", reply_markup=_reply_keyboard())


async def cmd_virtual(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.mode = "VIRTUAL"
    _close_submenus()
    if update.message:
        await update.message.reply_text("Switched to VIRTUAL mode.", reply_markup=_reply_keyboard())


async def cmd_autobet_on(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        state.chat_ids.add(update.effective_chat.id)
    state.auto_bet_on = True
    if update.message:
        await update.message.reply_text(
            f"{E_WIN} Auto-Bet STARTED ({state.mode} | Range {state.range_label} | B{state.block_index + 1}).",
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
    elif raw in RANGE_OPTIONS:
        l_min, l_max = RANGE_OPTIONS[raw]
        state.range_label = raw
        state.level_min = l_min
        state.level_max = l_max
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        _close_submenus()
        await update.message.reply_text(
            f"Range updated: {state.range_label} (Bet on L{l_min}-L{l_max}; >L{l_max} waits 5 wins -> next Block)",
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
    elif low == "rebalance":
        _, msg = await _perform_rebalance(reset_block=True)
        await update.message.reply_text(msg, reply_markup=_reply_keyboard())
    elif low == "reset":
        state.current_level = 1
        state.block_index = 0
        state.block_steps = [row[:] for row in DEFAULT_BLOCK_STEPS]
        state.waiting_for_5_wins = False
        state.signal_win_streak = 0
        state.block_wins_count = 0
        state.net_pnl = 0.0
        state.wins = 0
        state.losses = 0
        state.last_rebalance_balance = state.active_balance()
        await update.message.reply_text("State reset.", reply_markup=_reply_keyboard())
    elif low.startswith("target"):
        state.target_pnl = None if state.target_pnl is not None else 1000.0
        tgt_txt = "OFF" if state.target_pnl is None else f"{state.target_pnl:+.0f}"
        await update.message.reply_text(f"Target: {tgt_txt}", reply_markup=_reply_keyboard())
    elif low.startswith("wingo"):
        state.active_game = "WINGO"
        await update.message.reply_text("Active game: WINGO 30S", reply_markup=_reply_keyboard())
    elif low.startswith("trx"):
        await update.message.reply_text("TRX is disabled.", reply_markup=_reply_keyboard())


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
        await query.message.reply_text(f"Switched to {state.mode} mode.", reply_markup=_reply_keyboard())
    elif data == "cmd_toggle_autobet":
        state.auto_bet_on = not state.auto_bet_on
        await query.message.reply_text(
            f"Auto-Bet: {'RUN' if state.auto_bet_on else 'STOP'}",
            reply_markup=_reply_keyboard(),
        )
    elif data == "cmd_toggle_signal":
        state.signal_on = not state.signal_on
        await query.message.reply_text(f"Signal: {'ON' if state.signal_on else 'OFF'}")


# --- Web Server (Render port binding + health check) ---

async def _health_handler(request: web.Request) -> web.Response:
    return web.Response(text="OK")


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
    app.add_handler(CommandHandler("startbet", cmd_autobet_on))
    app.add_handler(CommandHandler("stopbet", cmd_autobet_off))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))

    port = int(os.getenv("PORT", "10000"))
    web_app = web.Application()
    web_app.router.add_get("/", _health_handler)
    web_app.router.add_get("/health", _health_handler)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"[BOOT] Web server listening on port {port}.", flush=True)

    await app.initialize()
    await app.start()
    if app.updater:
        await app.updater.start_polling(drop_pending_updates=True)

    wingo_task = asyncio.create_task(_wingo_poll_loop(app))
    trx_task = asyncio.create_task(_trx_poll_loop())

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        wingo_task.cancel()
        trx_task.cancel()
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
