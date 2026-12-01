import asyncio
import os
from typing import Dict, Optional
from aiohttp import web
from telegram import BotCommand, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from api_client import SixLotteryClient
from bankroll import BankrollState, VIRTUAL_START_BALANCE


SIGNAL_BOT_TOKEN = os.getenv("SIGNAL_BOT_TOKEN", "9204252768:AAGVjbFfPMGM4bBhdSGrD8Kc-Aq2Ba1Vk5g")
AUTOBET_BOT_TOKEN = (
    os.getenv("AUTO_BET_BOT_TOKEN")
    or os.getenv("AUTOBET_BOT_TOKEN")
    or "9000137926:AAFQi-c7aUyGn_ljfoctYtYw-7FKMwUkmcw"
)
SIGNAL_CHANNEL_ID = int(os.getenv("SIGNAL_CHANNEL_ID", "-1005916088541"))
ADMIN_USER_ID = int(os.getenv("ADMIN_USER_ID", "6492719468"))
TYPE_ID = int(os.getenv("GAME_TYPE_ID", "13"))
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "3.0"))
PORT = int(os.getenv("PORT", "10000"))


class SharedEngine:
    def __init__(self) -> None:
        self.client = SixLotteryClient()
        self.bankroll = BankrollState()
        self.bankroll.recalculate_blocks(force_reset_to_block1=True)

        self.current_side: str = "B"
        self.current_step: int = 1
        self.last_processed_issue: Optional[str] = None
        self.latest_signal: Optional[Dict[str, object]] = None

        self.autobet_running: bool = False
        self.pending_input: Optional[str] = None
        self.temp_username: str = ""
        self.logged_in_user: Optional[str] = None
        self.active_bet_record: Optional[Dict[str, object]] = None
        self.last_status_note: str = "Ready in VIRTUAL mode."


engine = SharedEngine()


def last_three_digits(issue: str) -> str:
    digits_only = "".join(ch for ch in str(issue) if ch.isdigit())
    return digits_only[-3:] if len(digits_only) >= 3 else digits_only.zfill(3)


def format_dashboard() -> str:
    b = engine.bankroll
    blk_idx = b.active_block_idx
    steps = b.block_steps[blk_idx] if blk_idx < len(b.block_steps) else []
    steps_str = " / ".join(str(x) for x in steps) if steps else "N/A"
    blocks_str = " | ".join(f"B{i+1}:{amt:,}" for i, amt in enumerate(b.blocks))

    sig_str = "None"
    if engine.latest_signal:
        sig_str = f"{engine.latest_signal['p3']}  {engine.latest_signal['code']}"

    gate_str = (
        f"2-Win Gate: {b.signal_wins_collected}/2"
        if b.waiting_two_wins_for_next_block
        else (f"4-Win Recovery: {b.recovery_wins_collected}/4" if blk_idx in (1, 2) else "Normal")
    )

    return (
        "6LOTTERY AUTO-BET CONTROL MENU\n"
        "\n"
        f" Mode: {b.mode} | State: {'RUNNING' if engine.autobet_running else 'STOPPED'}\n"
        f" Account: {engine.logged_in_user or 'Not Logged In'}\n"
        f" Balance: {b.current_balance:,.2f} | Net P/L: {b.session_net_pnl:+,.2f}\n"
        f" Entry Range: Level {b.entry_start} to {b.entry_end}\n"
        f" Blocks (1:2:4): {blocks_str}\n"
        f" Active Block: Block {blk_idx + 1} ({gate_str})\n"
        f" Level Steps: {steps_str} (2% fee factored)\n"
        f" Latest Signal: {sig_str}\n"
        f" Status: {engine.last_status_note}"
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
        [KeyboardButton("Refresh")],
    ]
    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True,
        is_persistent=False,
    )


async def send_menu(update: Update, header_note: Optional[str] = None, keep_keyboard: bool = True) -> None:
    if not update.message:
        return
    body = format_dashboard()
    text = f"{header_note}\n\n{body}" if header_note else body
    markup = build_reply_keyboard() if keep_keyboard else ReplyKeyboardRemove()
    await update.message.reply_text(
        text=text,
        reply_markup=markup,
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    await send_menu(update, "Choose Menu", keep_keyboard=True)


async def cmd_close(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_USER_ID and update.effective_user and update.effective_user.id != ADMIN_USER_ID:
        return
    if update.message:
        await update.message.reply_text(
            "Menu closed. Send /menu anytime to open again.",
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
            "LOGIN FORMAT (Step 2/2)\n"
            "\n"
            f"Username: {engine.temp_username}\n"
            "အခု Password ရိုက်ထည့်ပြီး ပို့ပေးပါ:"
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
            engine.last_status_note = f"Logged in as {engine.logged_in_user}."
        else:
            engine.last_status_note = msg
        await send_menu(update, keep_keyboard=True)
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
                engine.last_status_note = f"Custom range set to Level {s_lvl}{e_lvl}."
                await send_menu(update, keep_keyboard=True)
                return
        engine.last_status_note = "Invalid range. Use format like 3-5."
        await send_menu(update, keep_keyboard=True)
        return

    if text in ("Login", "Logout"):
        if engine.logged_in_user:
            engine.logged_in_user = None
            engine.client.token = None
            engine.autobet_running = False
            engine.last_status_note = "Logged out & Auto-Bet stopped."
            await send_menu(update, keep_keyboard=True)
        else:
            engine.pending_input = "LOGIN_USER"
            await update.message.reply_text(
                "LOGIN FORMAT (Step 1/2)\n"
                "\n"
                "Username / Phone ရိုက်ထည့်ပြီး ပို့ပေးပါ\n"
                "ဥပမာ: 959682555335",
                reply_markup=ReplyKeyboardRemove(),
            )
        return

    if text == "Balance":
        if b.mode == "REAL":
            ok, bal, msg = await engine.client.get_balance()
            if ok:
                b.set_balance(bal)
                b.recalculate_blocks(force_reset_to_block1=False)
                engine.last_status_note = f"REAL balance synced: {bal:,.2f}"
            else:
                engine.last_status_note = f"Balance fetch failed: {msg}"
        else:
            b.recalculate_blocks(force_reset_to_block1=False)
            engine.last_status_note = f"VIRTUAL balance: {b.current_balance:,.2f}"
        await send_menu(update, keep_keyboard=True)
        return

    if text in ("Start", "Stop"):
        if not engine.autobet_running:
            if b.mode == "REAL" and not engine.logged_in_user:
                engine.last_status_note = "Please Login first before starting REAL mode."
            else:
                if b.mode == "REAL":
                    ok, bal, _ = await engine.client.get_balance()
                    if ok:
                        b.set_balance(bal)
                b.recalculate_blocks(force_reset_to_block1=True)
                engine.autobet_running = True
                engine.last_status_note = "Auto-Bet STARTED."
        else:
            engine.autobet_running = False
            engine.active_bet_record = None
            engine.last_status_note = "Auto-Bet STOPPED."
        await send_menu(update, keep_keyboard=True)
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
            engine.last_status_note = "Switched to REAL mode."
        else:
            b.mode = "VIRTUAL"
            if b.virtual_balance <= 0:
                b.virtual_balance = VIRTUAL_START_BALANCE
            b.recalculate_blocks(force_reset_to_block1=True)
            engine.last_status_note = "Switched to VIRTUAL mode (10,000,000)."
        await send_menu(update, keep_keyboard=True)
        return

    if text.startswith("Range "):
        presets = [(3, 5), (4, 6), (3, 6)]
        cur = (b.entry_start, b.entry_end)
        nxt = presets[(presets.index(cur) + 1) % len(presets)] if cur in presets else (3, 5)
        b.entry_start, b.entry_end = nxt
        b.recalculate_blocks(force_reset_to_block1=False)
        engine.last_status_note = f"Entry range updated to Level {b.entry_start}{b.entry_end}."
        await send_menu(update, keep_keyboard=True)
        return

    if text == "Custom Range":
        engine.pending_input = "CUSTOM_RANGE"
        await update.message.reply_text(
            "CUSTOM RANGE FORMAT\n"
            "\n"
            "Level Range ရိုက်ထည့်ပါ\n"
            "ဥပမာ: 3-5 သို့မဟုတ် 4-7",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    if text == "Rebalance":
        b.recalculate_blocks(force_reset_to_block1=False)
        engine.last_status_note = "Blocks & Level steps re-partitioned manually."
        await send_menu(update, keep_keyboard=True)
        return

    if text == "Reset":
        engine.active_bet_record = None
        if b.mode == "VIRTUAL":
            b.virtual_balance = VIRTUAL_START_BALANCE
        b.session_net_pnl = 0.0
        b.recalculate_blocks(force_reset_to_block1=True)
        engine.last_status_note = "Session & blocks reset."
        await send_menu(update, keep_keyboard=True)
        return

    if text == "Refresh":
        engine.last_status_note = "Dashboard refreshed."
        await send_menu(update, keep_keyboard=True)
        return

    await send_menu(update, keep_keyboard=True)


async def process_new_result(
    issue: str,
    actual_bs: str,
    signal_app: Application,
) -> None:
    p3 = last_three_digits(issue)

    if engine.latest_signal is not None:
        prev_side = str(engine.latest_signal["side"])
        prev_step = int(engine.latest_signal["step"])
        prev_p3 = str(engine.latest_signal["p3"])

        if actual_bs == prev_side:
            await signal_app.bot.send_message(
                chat_id=SIGNAL_CHANNEL_ID,
                text=f"WIN  {prev_p3} ({prev_side}{prev_step})",
            )
            gate_msg = engine.bankroll.record_signal_win_event()
            if gate_msg:
                engine.last_status_note = gate_msg

            engine.current_step = 1
            engine.current_side = "S" if prev_side == "B" else "B"
        else:
            engine.current_step += 1

    if engine.active_bet_record and engine.active_bet_record.get("issue") == issue:
        bet_side = str(engine.active_bet_record["side"])
        bet_amt = int(engine.active_bet_record["amount"])
        won = (actual_bs == bet_side)
        outcome_note = engine.bankroll.record_bet_outcome(won=won, bet_amount=bet_amt)
        engine.last_status_note = f"[{p3}] {outcome_note}"
        engine.active_bet_record = None

    code = f"{engine.current_side}{engine.current_step}"
    engine.latest_signal = {
        "issue": issue,
        "p3": p3,
        "side": engine.current_side,
        "step": engine.current_step,
        "code": code,
    }
    await signal_app.bot.send_message(
        chat_id=SIGNAL_CHANNEL_ID,
        text=f"{p3}  {code}",
    )

    if engine.autobet_running:
        amt, reason = engine.bankroll.get_bet_amount_for_signal_level(engine.current_step)
        if amt is not None:
            if engine.bankroll.mode == "REAL":
                ok, resp_msg = await engine.client.place_bet(
                    issue_number=issue,
                    side=engine.current_side,
                    amount=amt,
                    type_id=TYPE_ID,
                )
                if ok:
                    engine.active_bet_record = {
                        "issue": issue,
                        "side": engine.current_side,
                        "amount": amt,
                    }
                    engine.last_status_note = f"REAL Bet {engine.current_side} {amt:,} on {p3} (L{engine.current_step})"
                else:
                    engine.last_status_note = f"Bet API error: {resp_msg}"
            else:
                engine.active_bet_record = {
                    "issue": issue,
                    "side": engine.current_side,
                    "amount": amt,
                }
                engine.last_status_note = f"VIRTUAL Bet {engine.current_side} {amt:,} on {p3} (L{engine.current_step})"
        else:
            engine.last_status_note = f"{p3} L{engine.current_step}: {reason}"


async def poll_loop(signal_app: Application) -> None:
    while True:
        try:
            history = await engine.client.get_history_list(type_id=TYPE_ID, page_size=5)
            if history:
                latest = history[0]
                issue = str(latest["issue"])
                bs = str(latest["bs"])
                if issue and issue != engine.last_processed_issue:
                    engine.last_processed_issue = issue
                    await process_new_result(issue=issue, actual_bs=bs, signal_app=signal_app)
        except Exception as exc:
            engine.last_status_note = f"Poll error: {exc}"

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
        await web_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(run_both_bots())
