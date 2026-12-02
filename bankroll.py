import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


VIRTUAL_START_BALANCE = 10_000_000.0
MIN_BET_UNIT = 100
PAYOUT_MULTIPLIER = 1.96  # 2% fee on 2x payout
GATE_WINS_REQUIRED = 5
RECOVERY_WINS_REQUIRED = 4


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

    waiting_gate_for_next_block: bool = False
    signal_wins_collected: int = 0
    recovery_wins_collected: int = 0

    @property
    def waiting_two_wins_for_next_block(self) -> bool:
        return self.waiting_gate_for_next_block

    @waiting_two_wins_for_next_block.setter
    def waiting_two_wins_for_next_block(self, val: bool) -> None:
        self.waiting_gate_for_next_block = bool(val)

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
    def _last_step_fee_bump(raw_last_step: int) -> int:
        """
        Add a clean buffer to the final step to cover the 2% fee of prior steps:
        < 10,000        -> +100    (400->500, 800->900, 1,600->1,700, 2,800->2,900)
        10,000 - 99,999 -> +1,000  (31,000->32,000)
        100,000+        -> +10,000, etc.
        """
        if raw_last_step <= 0:
            return MIN_BET_UNIT
        digits = len(str(int(raw_last_step)))
        power = max(2, digits - 2)
        return 10 ** power

    def _build_block_steps(self, base_step: int, steps_len: int) -> List[int]:
        if steps_len <= 0:
            return [0]
        if base_step < MIN_BET_UNIT:
            return [0 for _ in range(steps_len)]

        steps = [base_step * (1 << i) for i in range(steps_len)]
        if steps_len >= 2:
            steps[-1] += self._last_step_fee_bump(steps[-1])
        return steps

    def _compute_all_block_steps(self, bal: float, steps_len: int) -> List[List[int]]:
        usable = self._floor_hundred(bal)
        if steps_len <= 0:
            steps_len = 1

        if usable < MIN_BET_UNIT:
            return [[0 for _ in range(steps_len)] for _ in range(3)]

        block_parts = (1 << steps_len) - 1
        grand_parts = 7 * block_parts

        base_b1 = max(MIN_BET_UNIT, self._floor_hundred(usable / float(grand_parts)))

        def make_blocks(b1_base: int) -> List[List[int]]:
            return [
                self._build_block_steps(b1_base, steps_len),
                self._build_block_steps(b1_base * 2, steps_len),
                self._build_block_steps(b1_base * 4, steps_len),
            ]

        all_steps = make_blocks(base_b1)
        total_used = sum(sum(s) for s in all_steps)

        while base_b1 > MIN_BET_UNIT and total_used > usable:
            excess = total_used - usable
            step_down = max(MIN_BET_UNIT, self._floor_hundred(excess / float(grand_parts)))
            base_b1 = max(MIN_BET_UNIT, base_b1 - step_down)
            all_steps = make_blocks(base_b1)
            total_used = sum(sum(s) for s in all_steps)

        return all_steps

    def recalculate_blocks(self, force_reset_to_block1: bool = False) -> None:
        self.step_count = max(1, (self.entry_end - self.entry_start) + 1)
        self.block_steps = self._compute_all_block_steps(self.current_balance, self.step_count)
        self.blocks = [sum(steps) for steps in self.block_steps]

        if force_reset_to_block1:
            self.active_block_idx = 0
            self.block_step_idx = 0
            self.waiting_gate_for_next_block = False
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
        if self.waiting_gate_for_next_block:
            return None, f"Gate {self.signal_wins_collected}/{GATE_WINS_REQUIRED}"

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
        if self.waiting_gate_for_next_block:
            self.signal_wins_collected += 1
            if self.signal_wins_collected >= GATE_WINS_REQUIRED:
                self.waiting_gate_for_next_block = False
                self.signal_wins_collected = 0
                if self.active_block_idx + 1 < len(self.blocks):
                    self.active_block_idx += 1
                self.block_step_idx = 0
                self.recovery_wins_collected = 0
                return f"Gate cleared -> B{self.active_block_idx + 1}"
            return f"Gate {self.signal_wins_collected}/{GATE_WINS_REQUIRED}"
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
                if self.recovery_wins_collected >= RECOVERY_WINS_REQUIRED:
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

        cur_steps = self.block_steps[self.active_block_idx] if self.active_block_idx < len(self.block_steps) else []
        is_last_step_in_range = (self.block_step_idx + 1) >= len(cur_steps)

        if is_last_step_in_range:
            self.block_step_idx = 0
            if self.active_block_idx < len(self.blocks) - 1:
                self.waiting_gate_for_next_block = True
                self.signal_wins_collected = 0
                self.recovery_wins_collected = 0
                return f"LOSS -{amt:,.2f} (Wait {GATE_WINS_REQUIRED}W)"
            self.active_block_idx = 0
            self.recovery_wins_collected = 0
            return f"LOSS -{amt:,.2f} (B3 end)"

        self.block_step_idx += 1
        return f"LOSS -{amt:,.2f}"
