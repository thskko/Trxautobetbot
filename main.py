import asyncio
import os
from typing import Dict, List, Optional
from aiohttp import web
from telegram import BotCommand, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from api_client import SixLotteryClient
from bankroll import BankrollState, VIRTUAL_START_BALANCE
from strategy import ZeroSkipEnsemble


SIGNAL_BOT_TOKEN = os.getenv("SIGNAL_BOT_TOKEN", "9204252768:AAGVjbFfPMGM4bBhdSGrD8Kc-Aq2Ba1Vk5g")
AUTOBET_BOT_TOKEN = (
    os.getenv("AUTO_BET_BOT_TOKEN")
    or os.getenv("AUTOBET_BOT_TOKEN")
    or "9000137926:AAFQi-c7aUyGn_ljfoctYtYw-7FKMwUkmcw"
)
SIGNAL_CHANNEL_ID = int(os.getenv("SIGNAL_CHANNEL_ID", "-1005916088541"))
ADMIN_USER_ID = int(os.getenv("ADMIN_USER_ID", "6492719468"))
TYPE_ID = int(os.getenv("GAME_TYPE_ID", "13"))
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "1.5"))
PORT = int(os.getenv("PORT", "10000"))

SIGNAL_USERNAME = os.getenv("SIGNAL_USERNAME", "").strip()
SIGNAL_PASSWORD = os.getenv("SIGNAL_PASSWORD", "").strip()


class SharedEngine:
    def __init__(self) -> None:
        self.client = SixLotteryClient()
        self.signal_client = SixLotteryClient()
        self.bankroll = BankrollState()
        self.bankroll.recalculate_blocks(force_reset_to_block1=True)
        self.strategy = ZeroSkipEnsemble(max_history=200)

        self.current_side: str = "B"
        self.current_step: int = 1
        self.last_processed_issue: Optional[str] = None
        self.latest_signal: Optional[Dict[str, object]] = None
        self.signal_status: str = "Starting..."

        self.autobet_running: bool = False
        self.pending_input: Optional[str] = None
        self.temp_username: str = ""
        self.logged_in_user: Optional[str] = None
        self.active_bet_record: Optional[Dict[str, object]] = None
        self.last_status_note: str = "Ready in VIRTUAL mode."

        self.client.on_token_updated = self._sync_from_bet_client
        self.signal_client.on_token_updated = self._sync_from_signal_client

    def _sync_from_bet_client(self, src: SixLotteryClient) -> None:
        if src.username and self.signal_client.username == src.username:
            self.signal_client.apply_token_bundle(src.token, src.refresh_token, src.token_expires_at)

    def _sync_from_signal_client(self, src: SixLotteryClient) -> None:
        if src.username and self.logged_in_user == src.username:
            self.client.apply_token_bundle(src.token, src.refresh_token, src.token_expires_at)


engine = SharedEngine()


def last_three_digits(issue: str) -> str:
    digits_only = "".join(ch for ch in str(issue) if ch.isdigit())
    return digits_only[-3:] if len(digits_only) >= 3 else digits_only.zfill(3)


def format_full_info() -> str:
    b = engine.bankroll
    blk_idx = b.active_block_idx
    steps = b.block_steps[blk_idx] if blk_idx < len(b.block_steps) else []
    steps_str = " / ".join(str(x) for x in steps) if steps else "N/A"
    blocks_str = " | ".join(f"B{i+1}:{amt:,}" for i, amt in enumerate(b.blocks))

    sig_str = "None"
    if engine.latest_signal:
        conf = int(engine.latest_signal.get("confidence", 50))
        fire = " " if conf >= 75 else ""
        sig_str = f"{engine.latest_signal['p3']}  {engine.latest_signal['code']}{fire} ({conf}%)"

    gate_str = (
        f"2-Win Gate: {b.signal_wins_collected}/2"
        if b.waiting_two_wins_for_next_block
        else (f"4-Win Recovery: {b.recovery_wins_collected}/4" if blk_idx in (1, 2) else "Normal")
    )

    return (
        "BOT INFO\n"
        "\n"
        f"Mode: {b.mode} | Auto-Bet: {'RUNNING' if engine.autobet_running else 'STOPPED'}\n"
        f"Signal Bot: {engine.signal_status}\n"
        f"Engine: 6-Model Auto-Weight | Top: {engine.strategy.last_top_engine}\n"
        f"Signal Winrate: {engine.strategy.get_winrate_summary()}\n"
        f"Bet Account: {engine.logged_in_user or 'Not Logged In'}\n"
        f"Balance: {b.current_balance:,.2f} | Net P/L: {b.session_net_pnl:+,.2f}\n"
        f"Entry Range: Level {b.entry_start} to {b.entry_end}\n"
        f"Blocks (1:2:4): {blocks_str}\n"
        f"Active Block: Block {blk_idx + 1} ({gate_str})\n"
        f"Level Steps: {steps_str} (2% fee factored)\n"
        f"Latest Signal: {sig_str}\n"
        f"Last Status: {engine.last_status_note}"
    )


def build_reply_keyboard() -> ReplyKeyboardMarkup:
    b = engine.bankroll
    auth_label = "Logout" if engine.logged_in_user else "Login"
    run_label = "Stop" if engine.autobet_running else "Start"
    mode_label = "REAL" if b.mode == "VIRTUAL" else "VIRTUAL"
    range_label = f"Range {b.entry_start}-{b.entry_end}"

    keyboard = [
        [KeyboardButton(auth_label), KeyboardButton("Balance")],
        [KeyboardButton(run_label), KeyboardButton(mode_label)],
        [KeyboardButton(range_label), KeyboardButton("Custom Range")],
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
    await update.message.reply_text(
        text=msg,
        reply_markup=build_reply_keyboard() if with_menu else ReplyKeyboardRemove(),
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    await send_short_reply(update, "Menu ready.", with_menu=True)


async def cmd_close(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    if update.message:
        await update.message.reply_text(
            "Menu hidden.",
            reply_markup=ReplyKeyboardRemove(),
        )


async def on_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return

    text = update.message.text.strip()
    pending = engine.pending_input
    b = engine.bankroll

    if pending == "LOGIN_USER":
        engine.temp_username = text
        engine.pending_input = "LOGIN_PWD"
        await update.message.reply_text(
            f"Username: {engine.temp_username}\nPassword ရိုက်ထည့်ပြီး ပို့ပေးပါ:"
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
            engine.last_status_note = f"Logged in: {engine.logged_in_user}"
            await send_short_reply(update, f"Login successful ({engine.logged_in_user}).", with_menu=True)
        else:
            engine.last_status_note = msg
            await send_short_reply(update, msg, with_menu=True)
        return

    if pending == "CUSTOM_RANGE":
        engine.pending_input = None
        cleaned = text.replace("", "-").replace(" ", "")
        parts = cleaned.split("-")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            s_lvl, e_lvl = int(parts[0]), int(parts[1])
            if 1 <= s_lvl <= e_lvl <= 20:
                b.entry_start = s_lvl
                b.entry_end = e_lvl
                b.recalculate_blocks(force_reset_to_block1=False)
                engine.last_status_note = f"Range: Level {s_lvl}-{e_lvl}"
                await send_short_reply(update, f"Entry range set to Level {s_lvl}-{e_lvl}.", with_menu=True)
                return
        await send_short_reply(update, "Invalid format. Example: 3-5", with_menu=True)
        return

    if text in ("Login", "Logout"):
        if engine.logged_in_user:
            engine.logged_in_user = None
            engine.client.clear_auth()
            engine.autobet_running = False
            engine.active_bet_record = None
            engine.last_status_note = "Logged out."
            await send_short_reply(update, "Logged out. (Signal Bot 24/7 stays ON)", with_menu=True)
        else:
            engine.pending_input = "LOGIN_USER"
            await update.message.reply_text(
                "Username / Phone ရိုက်ထည့်ပြီး ပို့ပေးပါ\nဥပမာ: 959682555335",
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
                await send_short_reply(update, "REAL mode မစတင်မီ Login အရင်ဝင်ပါ။", with_menu=True)
                return
            if b.mode == "REAL":
                ok, bal, _ = await engine.client.get_balance()
                if ok:
                    b.set_balance(bal)
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.autobet_running = True
            engine.last_status_note = "Auto-Bet STARTED."
            await send_short_reply(update, f"Auto-Bet STARTED ({b.mode}).", with_menu=True)
        else:
            engine.autobet_running = False
            engine.active_bet_record = None
            engine.last_status_note = "Auto-Bet STOPPED."
            await send_short_reply(update, "Auto-Bet STOPPED. (Signal Bot 24/7 stays ON)", with_menu=True)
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
            engine.last_status_note = "Mode: REAL"
            await send_short_reply(update, "Switched to REAL mode.", with_menu=True)
        else:
            b.mode = "VIRTUAL"
            if b.virtual_balance <= 0:
                b.virtual_balance = VIRTUAL_START_BALANCE
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.last_status_note = "Mode: VIRTUAL"
            await send_short_reply(update, "Switched to VIRTUAL mode (10,000,000).", with_menu=True)
        return

    if text.startswith("Range "):
        presets = [(3, 5), (4, 6), (3, 6)]
        cur = (b.entry_start, b.entry_end)
        nxt = presets[(presets.index(cur) + 1) % len(presets)] if cur in presets else (3, 5)
        b.entry_start, b.entry_end = nxt
        b.recalculate_blocks(force_reset_to_block1=False)
        engine.last_status_note = f"Range: Level {b.entry_start}-{b.entry_end}"
        await send_short_reply(update, f"Range changed to Level {b.entry_start}-{b.entry_end}.", with_menu=True)
        return

    if text == "Custom Range":
        engine.pending_input = "CUSTOM_RANGE"
        await update.message.reply_text(
            "Level Range ရိုက်ထည့်ပါ (ဥပမာ: 3-5):",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    if text == "Rebalance":
        b.recalculate_blocks(force_reset_to_block1=False)
        await send_short_reply(update, f"Rebalanced: {' / '.join(str(x) for x in b.blocks)}", with_menu=True)
        return

    if text == "Reset":
        engine.active_bet_record = None
        if b.mode == "VIRTUAL":
            b.virtual_balance = VIRTUAL_START_BALANCE
        b.session_net_pnl = 0.0
        b.recalculate_blocks(force_reset_to_block1=True)
        await send_short_reply(update, "Reset complete.", with_menu=True)
        return

    if text == "Info":
        await send_short_reply(update, format_full_info(), with_menu=True)
        return

    await send_short_reply(update, "Menu ready.", with_menu=True)


async def resolve_target_issue(completed_issue: str) -> str:
    try:
        ok, active_issue, _ = await engine.signal_client.get_game_issue(type_id=TYPE_ID)
        if ok and active_issue and str(active_issue) != str(completed_issue):
            return str(active_issue)
    except Exception:
        pass

    digits_only = "".join(ch for ch in str(completed_issue) if ch.isdigit())
    if digits_only:
        return str(int(digits_only) + 1)
    return str(completed_issue)


async def process_new_result(
    history: List[Dict[str, object]],
    prev_processed_issue: Optional[str],
    signal_app: Application,
) -> None:
    latest = history[0]
    completed_issue = str(latest["issue"])
    history_map = {str(item["issue"]): str(item["bs"]) for item in history}

    # 1. Verify previous signal against its EXACT period result & update ensemble weights
    if engine.latest_signal is not None:
        prev_issue = str(engine.latest_signal["issue"])
        prev_side = str(engine.latest_signal["side"])
        prev_step = int(engine.latest_signal["step"])
        prev_p3 = str(engine.latest_signal["p3"])
        matched_bs = history_map.get(prev_issue)

        if matched_bs is not None:
            engine.strategy.update_weights(matched_bs, track_live_stats=True)

            if matched_bs == prev_side:
                await signal_app.bot.send_message(
                    chat_id=SIGNAL_CHANNEL_ID,
                    text=f" WIN  {prev_p3} ({prev_side}{prev_step}) ",
                )
                gate_msg = engine.bankroll.record_signal_win_event()
                if gate_msg and engine.autobet_running:
                    engine.last_status_note = gate_msg
                engine.current_step = 1
            else:
                engine.current_step += 1

    # 2. Push newly completed digits (oldest -> newest) into the Synthetic Price Curve
    if not engine.strategy.is_warmed_up:
        engine.strategy.warmup(list(reversed(history)))
    else:
        new_items: List[Dict[str, object]] = []
        for item in history:
            if str(item["issue"]) == prev_processed_issue:
                break
            new_items.append(item)
        for item in reversed(new_items):
            engine.strategy.push_digit(int(item["number"]))

    # 3. Verify active bet against its EXACT period result
    if engine.autobet_running and engine.active_bet_record:
        bet_issue = str(engine.active_bet_record["issue"])
        bet_result_bs = history_map.get(bet_issue)
        if bet_result_bs is not None:
            bet_side = str(engine.active_bet_record["side"])
            bet_amt = int(engine.active_bet_record["amount"])
            won = (bet_result_bs == bet_side)
            outcome_note = engine.bankroll.record_bet_outcome(won=won, bet_amount=bet_amt)
            engine.last_status_note = f"[{last_three_digits(bet_issue)}] {outcome_note}"
            engine.active_bet_record = None

    # 4. Predict next side with Zero-Skip 6-Engine Ensemble (Dynamic Side + Step)
    next_side, confidence, top_engine = engine.strategy.predict()
    engine.current_side = next_side

    target_issue = await resolve_target_issue(completed_issue)
    target_p3 = last_three_digits(target_issue)
    code = f"{engine.current_side}{engine.current_step}"
    engine.latest_signal = {
        "issue": target_issue,
        "p3": target_p3,
        "side": engine.current_side,
        "step": engine.current_step,
        "code": code,
        "confidence": confidence,
        "top_engine": top_engine,
    }

    fire_badge = " " if confidence >= 75 else ""
    await signal_app.bot.send_message(
        chat_id=SIGNAL_CHANNEL_ID,
        text=f"{target_p3}  {code}{fire_badge}",
    )

    if engine.autobet_running:
        amt, reason = engine.bankroll.get_bet_amount_for_signal_level(engine.current_step)
        if amt is not None:
            if engine.bankroll.mode == "REAL":
                ok, resp_msg = await engine.client.place_bet(
                    issue_number=target_issue,
                    side=engine.current_side,
                    amount=amt,
                    type_id=TYPE_ID,
                )
                if ok:
                    engine.active_bet_record = {
                        "issue": target_issue,
                        "side": engine.current_side,
                        "amount": amt,
                    }
                    engine.last_status_note = f"REAL Bet {engine.current_side} {amt:,} on {target_p3} (L{engine.current_step})"
                else:
                    engine.last_status_note = f"Bet API error: {resp_msg}"
            else:
                engine.active_bet_record = {
                    "issue": target_issue,
                    "side": engine.current_side,
                    "amount": amt,
                }
                engine.last_status_note = f"VIRTUAL Bet {engine.current_side} {amt:,} on {target_p3} (L{engine.current_step})"
        else:
            engine.last_status_note = f"{target_p3} L{engine.current_step}: {reason}"


async def poll_loop(signal_app: Application) -> None:
    if SIGNAL_USERNAME and SIGNAL_PASSWORD:
        engine.signal_client.set_credentials(SIGNAL_USERNAME, SIGNAL_PASSWORD)
        ok, msg = await engine.signal_client.login(SIGNAL_USERNAME, SIGNAL_PASSWORD)
        engine.signal_status = "24/7 ON (Auto-Auth)" if ok else f"Auth Error: {msg}"
        print(f"[SIGNAL] Initial login: {engine.signal_status}", flush=True)
    else:
        engine.signal_status = "Missing SIGNAL_USERNAME / SIGNAL_PASSWORD in Render Env"
        print(f"[SIGNAL] {engine.signal_status}", flush=True)

    while True:
        try:
            if not engine.signal_client.token and SIGNAL_USERNAME and SIGNAL_PASSWORD:
                ok = await engine.signal_client.ensure_authenticated(force=True)
                engine.signal_status = "24/7 ON (Auto-Auth)" if ok else f"Auth Error: {engine.signal_client.last_error}"

            fetch_size = 50 if not engine.strategy.is_warmed_up else 10
            history = await engine.signal_client.get_history_list(type_id=TYPE_ID, page_size=fetch_size)
            if history:
                engine.signal_status = "24/7 ON"
                completed_issue = str(history[0]["issue"])
                if completed_issue and completed_issue != engine.last_processed_issue:
                    prev_issue = engine.last_processed_issue
                    engine.last_processed_issue = completed_issue
                    await process_new_result(
                        history=history,
                        prev_processed_issue=prev_issue,
                        signal_app=signal_app,
                    )
            elif engine.signal_client.last_error:
                engine.signal_status = f"Poll Warning: {engine.signal_client.last_error}"
        except Exception as exc:
            engine.signal_status = f"Poll Error: {exc}"
            print(f"[SIGNAL] Poll exception: {exc}", flush=True)

        await asyncio.sleep(POLL_INTERVAL)


async def health_handler(request: web.Request) -> web.Response:
    return web.Response(text="OK")


async def start_web_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", health_handler)
    app.router.add_get("/health", health_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    return runner


async def run_both_bots() -> None:
    web_runner = await start_web_server()

    signal_app = Application.builder().token(SIGNAL_BOT_TOKEN).build()
    autobet_app = Application.builder().token(AUTOBET_BOT_TOKEN).build()

    autobet_app.add_handler(CommandHandler("start", cmd_menu))
    autobet_app.add_handler(CommandHandler("menu", cmd_menu))
    autobet_app.add_handler(CommandHandler("close", cmd_close))
    autobet_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_input))

    await signal_app.initialize()
    await autobet_app.initialize()

    await autobet_app.bot.set_my_commands([
        BotCommand("start", "Open the menu"),
        BotCommand("menu", "Show menu keyboard"),
        BotCommand("close", "Hide menu keyboard"),
    ])

    await signal_app.start()
    await autobet_app.start()

    await signal_app.updater.start_polling(drop_pending_updates=True)
    await autobet_app.updater.start_polling(drop_pending_updates=True)

    poll_task = asyncio.create_task(poll_loop(signal_app))

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        poll_task.cancel()
        await autobet_app.updater.stop()
        await signal_app.updater.stop()
        await autobet_app.stop()
        await signal_app.stop()
        await autobet_app.shutdown()
        await signal_app.shutdown()
        await engine.client.close()
        await engine.signal_client.close()
        await web_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(run_both_bots())
