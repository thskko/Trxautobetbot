import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

from aiohttp import web
from telethon import TelegramClient, events
from telethon.sessions import StringSession

# ==============================================================================
# 1. CONFIGURATION (MISTAKE 51 AREA ONLY)
# ==============================================================================
TRX_SOURCE_CHANNEL_ID = int(os.getenv("TRX_SOURCE_CHANNEL_ID", "-1003275175053"))
TRX_TARGET_TOPIC_ID = int(os.getenv("TRX_TARGET_TOPIC_ID", "886107"))  # Mistake 51 Area V2.0

TG_API_ID = int(os.getenv("TG_API_ID", "27943128"))
TG_API_HASH = os.getenv("TG_API_HASH") or "a4dcdb49ffb0a13a30e6060a73205"

DEFAULT_TG_SESSION_STRING = (
    "1BVtsOHUBu14qUdrvm-ox9anHNYBzrgtitLj3mqvwhG-kOYN4leYMcZzX3u7ROBkqLK3vcXe"
    "QPrUdcWK6o5OFHaaOcEAW6faAPGzeQuBji6P0v5xsZ-7Q0vI4ABbyJPkVec9HHztlvdyi7jCOq5"
    "Lvw8RZF28QLyKXDtovaZvXQSejZTC8g8dcELp4cqLT9TyyN7APCHcQ-HMDRaLqzftOKP_oPzz7"
    "S93Lj0n-TpioKXXVWedgLKH_t1C-zg-AgjI9p0yHPT64d7RLSyLQyCPe4VA-lGOkRjRYL5Y33L"
    "VaoVmoslGffbDz5_rify73nLrEUzQfMJPrWxG1aJay4sMz2uvSQ67DBeg="
)
TG_SESSION_STRING = (os.getenv("TG_SESSION_STRING") or DEFAULT_TG_SESSION_STRING).strip()

# Direct Bet Settings (typeId=13)
TRX_TYPE_ID = 13
TRX_BET_DELAY_SEC = float(os.getenv("TRX_BET_DELAY_SEC", "3.0"))
TRX_WINS_PER_BLOCK = int(os.getenv("TRX_WINS_PER_BLOCK", "3"))
TRX_MAX_LEVEL = int(os.getenv("TRX_MAX_LEVEL", "12"))

# Optional range bounds (ဥပမာ min=2, max=4; None ထားရင် range limit မရှိ)
TRX_RANGE_MIN: int | None = None
TRX_RANGE_MAX: int | None = None

# Thread-safe / Async Queues
trx_signal_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
trx_win_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()


# ==============================================================================
# 2. DATA MODELS & STATE
# ==============================================================================
@dataclass
class ParsedTrxSignal:
    period: int | None
    side: str  # "BIG" or "SMALL"
    raw_text: str
    msg_id: int
    topic_id: int | None


@dataclass
class TrxBotState:
    level: int = 1
    block: int = 1
    block_wins: int = 0
    total_wins: int = 0
    total_losses: int = 0
    total_skipped: int = 0

    # Signal ထွက်ထားပြီးနောက် WIN စောင့်နေသည့် state
    has_active_signal: bool = False
    active_signal_level: int | None = None
    active_signal_period: int | None = None
    active_signal_side: str | None = None
    active_signal_bet_placed: bool = False
    active_signal_amount: float = 0.0

    # Last seen signal period (silent skip tracking)
    last_signal_period: int | None = None

    # Deduplication sets
    seen_signal_msg_ids: set[int] = field(default_factory=set)
    seen_win_msg_ids: set[int] = field(default_factory=set)


state = TrxBotState()


# ==============================================================================
# 3. TOPIC & MESSAGE PARSING HELPERS
# ==============================================================================
def extract_topic_id(event: events.NewMessage.Event) -> int | None:
    """Forum topic ID သို့မဟုတ် reply root ID ကို ထုတ်ယူသည်။"""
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


def is_signal_message(text: str) -> bool:
    """Mistake 51 Area signal message ဟုတ်/မဟုတ် စစ်သည်။"""
    low = text.lower()
    has_side = ("big" in low) or ("small" in low)
    return ("ထိုးရန်" in text and has_side) or (re.search(r"\btrx\s+\d+\b", low) is not None and has_side)


def is_win_message(text: str) -> bool:
    """Signal စာသားမပါဘဲ WIN message သီးသန့် ဟုတ်/မဟုတ် စစ်သည်။"""
    if is_signal_message(text):
        return False
    low = text.lower()
    return ("win" in low) or ("🏅" in text)


def parse_trx_signal(payload: dict[str, Any]) -> ParsedTrxSignal | None:
    """Signal text ထဲမှ period နှင့် BIG/SMALL side ကို ဖတ်ယူသည်။"""
    text = (payload.get("text") or "").strip()
    if not is_signal_message(text):
        return None

    low = text.lower()
    side = "BIG" if "big" in low else ("SMALL" if "small" in low else "")
    if not side:
        return None

    period_match = re.search(r"\btrx\s+(\d+)\b", low)
    if not period_match:
        period_match = re.search(r"\b(\d{2,})\b", low)
    period = int(period_match.group(1)) if period_match else None

    return ParsedTrxSignal(
        period=period,
        side=side,
        raw_text=text,
        msg_id=int(payload.get("msg_id", 0)),
        topic_id=payload.get("topic_id"),
    )


def is_within_range(level: int) -> bool:
    """Range bounds သတ်မှတ်ထားလျှင် level က range အတွင်း ရှိ/မရှိ စစ်သည်။"""
    if TRX_RANGE_MIN is not None and level < TRX_RANGE_MIN:
        return False
    if TRX_RANGE_MAX is not None and level > TRX_RANGE_MAX:
        return False
    return True


def default_calc_stake(level: int, block: int) -> float:
    """လိုအပ်ပါက ကိုယ့် Martingale / stake formula ဖြင့် အစားထိုးနိုင်သည်။"""
    base = 100.0 * (2 ** max(0, level - 1))
    return float(int(round(base / 100.0)) * 100)


# ==============================================================================
# 4. RENDER WEB PORT SERVER
# ==============================================================================
async def start_health_server() -> web.AppRunner:
    """Render Web Service port scan timeout မဖြစ်စေရန် $PORT ပေါ်တွင် listen လုပ်သည်။"""
    app = web.Application()

    async def _health(request: web.Request) -> web.Response:
        return web.Response(text="OK")

    app.router.add_get("/", _health)
    app.router.add_get("/health", _health)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"[WEB] Health server listening on port {port}", flush=True)
    return runner


# ==============================================================================
# 5. TELETHON LISTENER (NO HISTORY POLLING, MISTAKE 51 AREA ONLY)
# ==============================================================================
async def run_telethon_listener(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
) -> None:
    """
    Telethon real-time listener:
    - History polling မသုံးဘဲ NewMessage event ကိုသာ ဖမ်းယူသည်။
    - TRX_SOURCE_CHANNEL_ID (-1003275175053) နှင့် TRX_TARGET_TOPIC_ID (886107) ကိုသာ ယူသည်။
    - Signal message ထွက်ပြီးနောက် တက်လာသော WIN message ကိုသာ trx_win_queue ထဲ ထည့်သည်။
    """
    if not TG_SESSION_STRING:
        print("[TELETHON] ERROR: TG_SESSION_STRING is missing!", flush=True)
        return

    client = TelegramClient(StringSession(TG_SESSION_STRING), TG_API_ID, TG_API_HASH)

    @client.on(events.NewMessage(chats=TRX_SOURCE_CHANNEL_ID))
    async def _on_trx_channel_msg(event: events.NewMessage.Event) -> None:
        if event.chat_id != TRX_SOURCE_CHANNEL_ID:
            return

        topic_id = extract_topic_id(event)
        if topic_id != TRX_TARGET_TOPIC_ID:
            return  # Mistake 51 Area (886107) မဟုတ်သော topic များကို လုံးဝကျော်မည်

        text = (event.raw_text or "").strip()
        if not text:
            return

        # 1) Signal message
        if is_signal_message(text):
            if event.id in state.seen_signal_msg_ids:
                return
            state.seen_signal_msg_ids.add(event.id)

            state.has_active_signal = True
            item = {
                "type": "SIGNAL",
                "chat_id": event.chat_id,
                "topic_id": topic_id,
                "msg_id": event.id,
                "text": text,
            }
            loop.call_soon_threadsafe(trx_signal_queue.put_nowait, item)
            return

        # 2) WIN message (Active signal ထွက်ထားပြီးနောက် လာသော WIN ကိုသာ ယူမည်)
        if is_win_message(text):
            if event.id in state.seen_win_msg_ids:
                return
            if not state.has_active_signal:
                return

            state.seen_win_msg_ids.add(event.id)
            state.has_active_signal = False
            item = {
                "type": "WIN",
                "chat_id": event.chat_id,
                "topic_id": topic_id,
                "msg_id": event.id,
                "text": text,
            }
            loop.call_soon_threadsafe(trx_win_queue.put_nowait, item)
            return

    await client.connect()
    if not await client.is_user_authorized():
        print("[TELETHON] ERROR: User session is not authorized!", flush=True)
        await client.disconnect()
        return

    print(
        f"[TELETHON] Listening live to Mistake 51 Area "
        f"(chat_id={TRX_SOURCE_CHANNEL_ID}, topic_id={TRX_TARGET_TOPIC_ID})...",
        flush=True,
    )

    try:
        while not stop_event.is_set():
            await asyncio.sleep(1.0)
    finally:
        await client.disconnect()
        print("[TELETHON] Disconnected cleanly.", flush=True)


# ==============================================================================
# 6. QUEUE CONSUMERS & PROGRESSION ENGINE
# ==============================================================================
async def consume_trx_signals(
    place_direct_bet_fn: Callable[[int, str, float, int, int], Awaitable[dict[str, Any]]],
    notify_fn: Callable[[str], Awaitable[None]],
    calc_stake_fn: Callable[[int, int], float] = default_calc_stake,
    stop_event: asyncio.Event | None = None,
) -> None:
    print("[TRX_SIGNAL_CONSUMER] Started.", flush=True)

    while True:
        if stop_event and stop_event.is_set() and trx_signal_queue.empty():
            break

        try:
            payload = await asyncio.wait_for(trx_signal_queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue

        try:
            sig = parse_trx_signal(payload)
            if not sig:
                trx_signal_queue.task_done()
                continue

            # Signal မထွက်ဘဲ ကျော်သွားသော round များကို silent skip မှတ်တမ်းတင်ခြင်း
            if (
                state.last_signal_period is not None
                and sig.period is not None
                and sig.period > state.last_signal_period + 1
            ):
                silent_skips = sig.period - state.last_signal_period - 1
                state.total_skipped += silent_skips
                print(
                    f"[TRX_SILENT_SKIP] Skipped {silent_skips} rounds "
                    f"({state.last_signal_period + 1}..{sig.period - 1}) silently. "
                    f"Keeping level=L{state.level}",
                    flush=True,
                )

            if sig.period is not None:
                state.last_signal_period = sig.period

            # Signal တက်တိုင်း sequential level progression (1 -> 2 -> 3 -> 4...)
            current_level = state.level
            if state.level < TRX_MAX_LEVEL:
                state.level += 1
            else:
                state.level = 1

            state.active_signal_level = current_level
            state.active_signal_period = sig.period
            state.active_signal_side = sig.side
            state.active_signal_bet_placed = False
            state.active_signal_amount = 0.0

            if not is_within_range(current_level):
                state.total_skipped += 1
                msg = (
                    f"⏭️ SKIP [TRX | typeId={TRX_TYPE_ID}] • {sig.period or '-'} — {sig.side} "
                    f"(Out of Range @ L{current_level} → Next L{state.level}) | Block {state.block}"
                )
                print(f"[TRX_RANGE_SKIP] {msg}", flush=True)
                await notify_fn(msg)
                trx_signal_queue.task_done()
                continue

            stake = calc_stake_fn(current_level, state.block)
            state.active_signal_amount = stake

            if TRX_BET_DELAY_SEC > 0:
                await asyncio.sleep(TRX_BET_DELAY_SEC)

            bet_res = await place_direct_bet_fn(
                TRX_TYPE_ID,
                sig.side,
                stake,
                current_level,
                state.block,
            )

            placed = bool(bet_res.get("ok", True))
            state.active_signal_bet_placed = placed

            if placed:
                msg = (
                    f"🎯 BET [TRX | typeId={TRX_TYPE_ID}] • {sig.period or '-'} — {sig.side} "
                    f"(L{current_level}) | 💰 {stake:,.0f} | Block {state.block}"
                )
            else:
                msg = (
                    f"⚠️ BET FAILED [TRX | typeId={TRX_TYPE_ID}] • {sig.period or '-'} — {sig.side} "
                    f"(L{current_level}) | Reason: {bet_res.get('error', 'unknown')}"
                )

            print(f"[TRX_BET] {msg}", flush=True)
            await notify_fn(msg)

        except Exception as exc:
            print(f"[TRX_SIGNAL_CONSUMER] Error: {exc!r}", flush=True)
        finally:
            trx_signal_queue.task_done()


async def consume_trx_wins(
    notify_fn: Callable[[str], Awaitable[None]],
    stop_event: asyncio.Event | None = None,
) -> None:
    print("[TRX_WIN_CONSUMER] Started.", flush=True)

    while True:
        if stop_event and stop_event.is_set() and trx_win_queue.empty():
            break

        try:
            payload = await asyncio.wait_for(trx_win_queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue

        try:
            win_level = (
                state.active_signal_level
                if state.active_signal_level is not None
                else max(1, state.level - 1)
            )
            win_period = state.active_signal_period

            state.total_wins += 1
            state.block_wins += 1
            state.level = 1

            block_advanced = False
            if state.block_wins >= TRX_WINS_PER_BLOCK:
                state.block += 1
                state.block_wins = 0
                block_advanced = True

            state.has_active_signal = False
            state.active_signal_level = None
            state.active_signal_period = None
            state.active_signal_side = None
            state.active_signal_bet_placed = False
            state.active_signal_amount = 0.0

            block_note = (
                f" → Block {state.block}!"
                if block_advanced
                else f" (Block {state.block}: {state.block_wins}/{TRX_WINS_PER_BLOCK} wins)"
            )
            msg = (
                f"✅ WIN [TRX | typeId={TRX_TYPE_ID}] • {win_period or '-'} "
                f"(L{win_level} -> L1){block_note}"
            )
            print(f"[TRX_WIN] {msg}", flush=True)
            await notify_fn(msg)

        except Exception as exc:
            print(f"[TRX_WIN_CONSUMER] Error: {exc!r}", flush=True)
        finally:
            trx_win_queue.task_done()


# ==============================================================================
# 7. DEFAULT HOOKS & MAIN ENTRYPOINT
# ==============================================================================
async def default_place_direct_bet(
    type_id: int,
    side: str,
    amount: float,
    level: int,
    block: int,
) -> dict[str, Any]:
    print(
        f"[DIRECT_BET_CALL] typeId={type_id} side={side} amount={amount} level=L{level} block={block}",
        flush=True,
    )
    return {"ok": True}


async def default_notify(message: str) -> None:
    print(f"[NOTIFY] {message}", flush=True)


async def main() -> None:
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    runner = await start_health_server()

    tasks = [
        asyncio.create_task(run_telethon_listener(loop, stop_event)),
        asyncio.create_task(
            consume_trx_signals(
                place_direct_bet_fn=default_place_direct_bet,
                notify_fn=default_notify,
                calc_stake_fn=default_calc_stake,
                stop_event=stop_event,
            )
        ),
        asyncio.create_task(
            consume_trx_wins(
                notify_fn=default_notify,
                stop_event=stop_event,
            )
        ),
    ]

    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        pass
    finally:
        stop_event.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
