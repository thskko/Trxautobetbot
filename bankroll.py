import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


VIRTUAL_START_BALANCE = 10_000_000.0
MIN_BET_UNIT = 100
PAYOUT_MULTIPLIER = 1.96  # 2% fee on 2x payout


@dataclass
class BankrollState:
    mode: str = "VIRTUAL"
    virtual_balance: float = VIRTUAL_START_BALANCE
    real_balance: float = 0.0
    session_net_pnl: float = 0.0

    entry_start: int = 3
    entry_end: int = 5
    step_count: int = 3

    blocks: List[int] = field(default_factory=lambda: [0, 0, 0])
    block_steps: List[List[int]] = field(default_factory=lambda: [[], [], []])
    active_block_idx: int = 0
    block_step_idx: int = 0

    waiting_two_wins_for_next_block: bool = False
    signal_wins_collected: int = 0
    recovery_wins_collected: int = 0

    @property
    def current_balance(self) -> float:
        return self.virtual_balance if self.mode == "VIRTUAL" else self.real_balance

    def set_balance(self, bal: float) -> None:
        if self.mode == "VIRTUAL":
            self.virtual_balance = max(0.0, float(bal))
        else:
            self.real_balance = max(0.0, float(bal))

    @staticmethod
    def _floor_hundred(amount: float) -> int:
        if amount <= 0:
            return 0
        return int(math.floor(amount / MIN_BET_UNIT) * MIN_BET_UNIT)

    @staticmethod
    def _ceil_hundred(amount: float) -> int:
        if amount <= 0:
            return 0
        return int(math.ceil(amount / MIN_BET_UNIT) * MIN_BET_UNIT)

    def _split_block_ascending(self, block_budget: int, steps_len: int) -> List[int]:
        """
        Split a block budget into round hundreds (100-unit) in ascending
        'low -> medium -> high' order so winning at the final step covers
        prior losses + 2% fee (1.96x) and leaves net profit when budget allows.
        """
        budget = self._floor_hundred(block_budget)
        if steps_len <= 0 or budget < MIN_BET_UNIT:
            return [0 for _ in range(max(1, steps_len))]

        if steps_len == 1:
            return [budget]

        if steps_len == 2:
            s1 = max(MIN_BET_UNIT, self._floor_hundred(budget * 0.30))
            if s1 >= budget:
                s1 = max(MIN_BET_UNIT, budget - MIN_BET_UNIT)
            s2 = max(s1 + MIN_BET_UNIT, budget - s1) if budget > s1 + MIN_BET_UNIT else budget
            if s1 + s2 > budget:
                s1 = max(MIN_BET_UNIT, self._floor_hundred(budget * 0.35))
                s2 = max(s1, budget - s1)
            return [s1, s2]

        # Standard 3-step 'low -> medium -> high' calculation
        base = max(MIN_BET_UNIT, self._floor_hundred(budget / 8.0))
        s1 = base
        s2 = max(s1 + MIN_BET_UNIT, self._floor_hundred(s1 * 2.0))
        if s2 >= budget:
            s2 = max(s1, budget - s1)

        prior_loss = s1 + s2
        if budget > prior_loss:
            # Minimum final bet needed so final_bet * 1.96 > prior_loss + final_bet
            # => final_bet * 0.96 > prior_loss => final_bet > prior_loss / 0.96
            min_profitable_s3 = self._ceil_hundred((prior_loss / 0.96) + 1.0)
            available_for_s3 = budget - prior_loss
            if min_profitable_s3 <= available_for_s3:
                s3 = available_for_s3
            else:
                s3 = available_for_s3
        else:
            s3 = MIN_BET_UNIT

        out = [s1, s2, s3]
        # Ensure ascending 'low -> medium -> high' whenever budget permits
        if len(out) == 3 and out[0] <= out[1] <= out[2]:
            return out

        # Fallback for tight budgets (e.g., 400 - 700)
        rem = budget
        fallback: List[int] = []
        for idx in range(steps_len):
            left_steps = steps_len - idx
            if idx == steps_len - 1:
                fallback.append(max(0, rem))
            else:
                share = self._floor_hundred(rem / float(left_steps * 1.5))
                share = max(MIN_BET_UNIT, min(share, rem - MIN_BET_UNIT * (left_steps - 1)))
                if share < MIN_BET_UNIT:
                    share = 0
                fallback.append(share)
                rem = max(0, rem - share)

        for i in range(1, len(fallback)):
            if fallback[i] < fallback[i - 1] and fallback[i] > 0:
                fallback[i] = fallback[i - 1]
        return fallback

    def _compute_blocks_from_balance(self, bal: float) -> List[int]:
        """
        Split total balance into 1:2:4 blocks in round hundreds (100-unit).
        If balance grows beyond standard 3-block sizing, Block 3 absorbs the
        surplus so larger multi-step/high-tier bets scale cleanly.
        """
        usable = self._floor_hundred(bal)
        if usable < MIN_BET_UNIT * 3:
            b1 = usable if usable >= MIN_BET_UNIT else 0
            return [b1, 0, 0]

        b1 = max(MIN_BET_UNIT, self._floor_hundred(usable / 7.0))
        b2 = max(b1, self._floor_hundred(b1 * 2.0))
        b3 = max(b2, usable - b1 - b2)

        if b1 + b2 + b3 > usable:
            b3 = max(0, usable - b1 - b2)
        return [b1, b2, b3]

    def recalculate_blocks(self, force_reset_to_block1: bool = False) -> None:
        self.step_count = max(1, (self.entry_end - self.entry_start) + 1)
        self.blocks = self._compute_blocks_from_balance(self.current_balance)
        self.block_steps = [
            self._split_block_ascending(blk_amt, self.step_count)
            for blk_amt in self.blocks
        ]

        if force_reset_to_block1:
            self.active_block_idx = 0
            self.block_step_idx = 0
            self.waiting_two_wins_for_next_block = False
            self.signal_wins_collected = 0
            self.recovery_wins_collected = 0
        else:
            if self.active_block_idx >= len(self.blocks):
                self.active_block_idx = max(0, len(self.blocks) - 1)
            cur_steps = self.block_steps[self.active_block_idx]
            if self.block_step_idx >= len(cur_steps):
                self.block_step_idx = 0

    def get_bet_amount_for_signal_level(self, signal_level: int) -> Tuple[Optional[int], str]:
        if signal_level < self.entry_start:
            return None, f"Waiting L{self.entry_start}"
        if signal_level > self.entry_end:
            return None, f"Above L{self.entry_end}"
        if self.waiting_two_wins_for_next_block:
            return None, f"Gate {self.signal_wins_collected}/2"

        blk_idx = self.active_block_idx
        if blk_idx >= len(self.block_steps):
            return None, "No block"

        steps = self.block_steps[blk_idx]
        s_idx = signal_level - self.entry_start
        if s_idx < 0 or s_idx >= len(steps):
            return None, "Step out of range"

        amt = int(steps[s_idx])
        if amt < MIN_BET_UNIT:
            return None, "Low balance"
        if amt > self.current_balance:
            return None, "Insufficient bal"

        self.block_step_idx = s_idx
        return amt, "OK"

    def record_signal_win_event(self) -> Optional[str]:
        if self.waiting_two_wins_for_next_block:
            self.signal_wins_collected += 1
            if self.signal_wins_collected >= 2:
                self.waiting_two_wins_for_next_block = False
                self.signal_wins_collected = 0
                if self.active_block_idx + 1 < len(self.blocks):
                    self.active_block_idx += 1
                self.block_step_idx = 0
                self.recovery_wins_collected = 0
                return f"Gate cleared -> B{self.active_block_idx + 1}"
            return f"Gate {self.signal_wins_collected}/2"
        return None

    def record_bet_outcome(self, won: bool, bet_amount: int) -> str:
        amt = float(bet_amount)
        if won:
            profit = amt * (PAYOUT_MULTIPLIER - 1.0)
            self.session_net_pnl += profit
            if self.mode == "VIRTUAL":
                self.virtual_balance += profit
            else:
                self.real_balance += profit

            self.block_step_idx = 0
            if self.active_block_idx in (1, 2):
                self.recovery_wins_collected += 1
                if self.recovery_wins_collected >= 4:
                    self.active_block_idx = 0
                    self.recovery_wins_collected = 0
                    self.recalculate_blocks(force_reset_to_block1=False)
                    return f"WIN +{profit:,.2f} (Reset B1)"
            return f"WIN +{profit:,.2f}"

        self.session_net_pnl -= amt
        if self.mode == "VIRTUAL":
            self.virtual_balance = max(0.0, self.virtual_balance - amt)
        else:
            self.real_balance = max(0.0, self.real_balance - amt)

        self.recovery_wins_collected = 0
        cur_steps = self.block_steps[self.active_block_idx] if self.active_block_idx < len(self.block_steps) else []
        is_last_step_in_range = (self.block_step_idx + 1) >= len(cur_steps)

        if is_last_step_in_range:
            self.block_step_idx = 0
            if self.active_block_idx < len(self.blocks) - 1:
                self.waiting_two_wins_for_next_block = True
                self.signal_wins_collected = 0
                return f"LOSS -{amt:,.2f} (Wait 2W)"
            self.active_block_idx = 0
            return f"LOSS -{amt:,.2f} (B3 end)"

        self.block_step_idx += 1
        return f"LOSS -{amt:,.2f}"
