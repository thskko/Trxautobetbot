from dataclasses import dataclass, field
from typing import List, Optional, Tuple


FEE_RATE = 0.02                 # 2% betting fee
REBALANCE_GROWTH = 0.10         # +10% balance growth trigger
VIRTUAL_START_BALANCE = 10_000_000.0  # သိန်းတစ်ရာ (10,000,000)


def round_to_hundred(val: float) -> int:
    """Rounds value to nearest 100 (ရာစွန်း)."""
    if val <= 0:
        return 0
    return int(round(val / 100.0) * 100)


def split_block_three_steps(block_amount: int, num_steps: int) -> List[int]:
    """
    Splits a block amount into `num_steps` using 1:2:4 weights rounded to 100 (ရာစွန်း),
    factoring in the 2% fee so gross bet + fee fits inside the block.
    """
    if num_steps <= 0 or block_amount < 100:
        return []

    usable = block_amount / (1.0 + FEE_RATE)
    weights = [2 ** i for i in range(num_steps)]
    total_w = sum(weights)

    steps: List[int] = []
    allocated = 0.0

    for idx, w in enumerate(weights):
        if idx < num_steps - 1:
            raw_amt = usable * (w / total_w)
            amt = max(100, round_to_hundred(raw_amt))
            min_needed_after = (num_steps - 1 - idx) * 100 * (1.0 + FEE_RATE)
            max_allowed_gross = max(100.0, block_amount - allocated - min_needed_after)
            max_amt = max(100, (int(max_allowed_gross / (1.0 + FEE_RATE)) // 100) * 100)
            amt = min(amt, max_amt)
        else:
            rem_gross = max(100.0, block_amount - allocated)
            amt = max(100, (int(rem_gross / (1.0 + FEE_RATE)) // 100) * 100)

        steps.append(amt)
        allocated += amt * (1.0 + FEE_RATE)

    return steps


def partition_balance_into_blocks(total_balance: float) -> List[int]:
    """
    Partitions account balance into 3 blocks (1:2:4 ratio) rounded to 100 (ရာစွန်း).
    """
    b = max(0.0, float(total_balance))
    if b < 300:
        return [0, 0, 0]

    unit = b / 7.0
    block1 = max(100, round_to_hundred(unit * 1.0))
    block2 = max(100, round_to_hundred(unit * 2.0))
    if block2 < block1:
        block2 = block1

    rem = max(0, round_to_hundred(b) - block1 - block2)
    block3 = max(block2, rem)

    total_hundreds = (int(b) // 100) * 100
    while block1 + block2 + block3 > total_hundreds and block3 > 100:
        block3 -= 100
        if block1 + block2 + block3 > total_hundreds and block2 > 100:
            block2 -= 100
        if block1 + block2 + block3 > total_hundreds and block1 > 100:
            block1 -= 100

    return [block1, block2, block3]


@dataclass
class BankrollState:
    mode: str = "VIRTUAL"  # "VIRTUAL" or "REAL"
    virtual_balance: float = VIRTUAL_START_BALANCE
    real_balance: float = 0.0

    entry_start: int = 3
    entry_end: int = 5

    base_partition_balance: float = 0.0
    blocks: List[int] = field(default_factory=lambda: [0, 0, 0])
    block_steps: List[List[int]] = field(default_factory=lambda: [[], [], []])

    active_block_idx: int = 0
    waiting_two_wins_for_next_block: bool = False
    signal_wins_collected: int = 0
    recovery_wins_collected: int = 0

    level_step_index: int = 0
    session_net_pnl: float = 0.0

    @property
    def num_entry_levels(self) -> int:
        return max(1, self.entry_end - self.entry_start + 1)

    @property
    def current_balance(self) -> float:
        return self.virtual_balance if self.mode == "VIRTUAL" else self.real_balance

    def set_balance(self, new_balance: float) -> None:
        if self.mode == "VIRTUAL":
            self.virtual_balance = max(0.0, float(new_balance))
        else:
            self.real_balance = max(0.0, float(new_balance))

    def recalculate_blocks(self, force_reset_to_block1: bool = False) -> None:
        bal = self.current_balance
        self.base_partition_balance = bal
        self.blocks = partition_balance_into_blocks(bal)
        self.block_steps = [
            split_block_three_steps(blk, self.num_entry_levels)
            for blk in self.blocks
        ]
        self.level_step_index = 0
        if force_reset_to_block1:
            self.active_block_idx = 0
            self.waiting_two_wins_for_next_block = False
            self.signal_wins_collected = 0
            self.recovery_wins_collected = 0

    def check_and_rebalance_on_growth(self) -> bool:
        if self.base_partition_balance <= 0:
            self.recalculate_blocks(force_reset_to_block1=False)
            return True
        if self.current_balance >= self.base_partition_balance * (1.0 + REBALANCE_GROWTH):
            self.recalculate_blocks(force_reset_to_block1=False)
            return True
        return False

    def get_bet_amount_for_signal_level(self, signal_level: int) -> Tuple[Optional[int], str]:
        if self.waiting_two_wins_for_next_block:
            return None, f"Waiting 2 Signal Wins ({self.signal_wins_collected}/2) for Block {self.active_block_idx + 2}"

        if signal_level < self.entry_start or signal_level > self.entry_end:
            return None, f"Outside entry range {self.entry_start}-{self.entry_end}"

        step_idx = signal_level - self.entry_start
        steps = self.block_steps[self.active_block_idx]
        if step_idx >= len(steps):
            return None, "No step configured"

        amount = steps[step_idx]
        fee = amount * FEE_RATE
        if amount < 100 or self.current_balance < (amount + fee):
            return None, "Insufficient balance for bet + 2% fee"

        return amount, "OK"

    def record_signal_win_event(self) -> Optional[str]:
        if self.waiting_two_wins_for_next_block:
            self.signal_wins_collected += 1
            if self.signal_wins_collected >= 2:
                self.waiting_two_wins_for_next_block = False
                self.signal_wins_collected = 0
                if self.active_block_idx < 2:
                    self.active_block_idx += 1
                self.level_step_index = 0
                return f"2 Signal Wins complete -> Activated Block {self.active_block_idx + 1}"
        return None

    def record_bet_outcome(self, won: bool, bet_amount: int, payout_multiplier: float = 1.96) -> str:
        fee = bet_amount * FEE_RATE
        if won:
            gross_profit = bet_amount * (payout_multiplier - 1.0)
            net_profit = gross_profit - fee
            self.set_balance(self.current_balance + net_profit)
            self.session_net_pnl += net_profit
            self.level_step_index = 0

            note = f"WIN (+{net_profit:,.2f} net after 2% fee)"
            if self.active_block_idx in (1, 2):
                self.recovery_wins_collected += 1
                note += f" | Recovery {self.recovery_wins_collected}/4"
                if self.recovery_wins_collected >= 4:
                    self.recovery_wins_collected = 0
                    self.recalculate_blocks(force_reset_to_block1=True)
                    note += " -> 4 Wins reached! Returned to Block 1 & re-partitioned."
                    return note

            self.check_and_rebalance_on_growth()
            return note
        else:
            total_loss = bet_amount + fee
            self.set_balance(self.current_balance - total_loss)
            self.session_net_pnl -= total_loss

            note = f"LOSS (-{total_loss:,.2f} incl. 2% fee)"
            if self.level_step_index >= self.num_entry_levels - 1:
                self.level_step_index = 0
                self.waiting_two_wins_for_next_block = True
                self.signal_wins_collected = 0
                if self.active_block_idx < 2:
                    note += f" -> Block {self.active_block_idx + 1} finished on loss; waiting 2 Signal Wins for Block {self.active_block_idx + 2}."
                else:
                    note += " -> Block 3 finished on loss; waiting 2 Signal Wins to retry Block 3."
            else:
                self.level_step_index += 1

            return note
