import math
from typing import Dict, List, Optional, Tuple


class ZeroSkipEnsemble:
    """
    Zero-Skip 6-Engine Online Auto-Weighting Ensemble built on a
    Digit-Magnitude Synthetic Price Curve (delta = digit - 4.5).
    """

    ENGINE_NAMES = (
        "smc",
        "zscore_sweep",
        "ha_ema",
        "regime",
        "ngram",
        "gravity",
    )

    def __init__(self, max_history: int = 200) -> None:
        self.max_history = max_history
        self.digits: List[int] = []
        self.bs_list: List[str] = []
        self.curve: List[float] = []

        self.weights: Dict[str, float] = {name: 1.0 for name in self.ENGINE_NAMES}
        self.last_votes: Dict[str, int] = {}
        self.last_pred_side: Optional[str] = None
        self.last_confidence: int = 50
        self.last_top_engine: str = "smc"

        self.recent_outcomes: List[bool] = []
        self.total_live_preds: int = 0
        self.total_live_wins: int = 0
        self.is_warmed_up: bool = False

    @staticmethod
    def _digit_to_bs(digit: int) -> str:
        return "B" if int(digit) >= 5 else "S"

    def push_digit(self, digit: int) -> None:
        d = int(digit) % 10
        delta = d - 4.5
        prev_val = self.curve[-1] if self.curve else 0.0

        self.digits.append(d)
        self.bs_list.append(self._digit_to_bs(d))
        self.curve.append(prev_val + delta)

        if len(self.digits) > self.max_history:
            self.digits.pop(0)
            self.bs_list.pop(0)
            self.curve.pop(0)

    def warmup(self, history_oldest_to_newest: List[Dict[str, object]]) -> None:
        """Replay recent history oldest -> newest to calibrate engine weights."""
        self.digits.clear()
        self.bs_list.clear()
        self.curve.clear()
        self.weights = {name: 1.0 for name in self.ENGINE_NAMES}
        self.last_votes.clear()

        if not history_oldest_to_newest:
            self.is_warmed_up = True
            return

        seed_count = min(5, len(history_oldest_to_newest))
        for item in history_oldest_to_newest[:seed_count]:
            self.push_digit(int(item["number"]))

        for item in history_oldest_to_newest[seed_count:]:
            self.predict()
            actual_bs = str(item["bs"])
            self.update_weights(actual_bs, track_live_stats=False)
            self.push_digit(int(item["number"]))

        self.is_warmed_up = True

    def _build_candles(self, size: int = 3) -> List[Tuple[float, float, float, float]]:
        """Build non-overlapping synthetic OHLC candles anchored to the newest tick."""
        n = len(self.curve)
        if n < size:
            if n == 0:
                return []
            return [(0.0, max(self.curve), min(self.curve), self.curve[-1])]

        start = n % size
        candles: List[Tuple[float, float, float, float]] = []
        for idx in range(start, n, size):
            seg = self.curve[idx : idx + size]
            o = self.curve[idx - 1] if idx > 0 else seg[0] - (self.digits[idx] - 4.5)
            h = max(o, max(seg))
            l = min(o, min(seg))
            c = seg[-1]
            candles.append((o, h, l, c))
        return candles

    def _vote_smc(self) -> int:
        """Engine 1: Synthetic SMC (BOS / CHoCH on 3-round weighted candles)."""
        candles = self._build_candles(size=3)
        if len(candles) < 3:
            return 1 if (self.digits and self.digits[-1] >= 5) else -1

        swing_highs: List[float] = []
        swing_lows: List[float] = []
        for i in range(1, len(candles) - 1):
            if candles[i][1] >= candles[i - 1][1] and candles[i][1] >= candles[i + 1][1]:
                swing_highs.append(candles[i][1])
            if candles[i][2] <= candles[i - 1][2] and candles[i][2] <= candles[i + 1][2]:
                swing_lows.append(candles[i][2])

        o, h, l, c = candles[-1]
        if swing_highs and c > swing_highs[-1]:
            return 1  # Bullish BOS
        if swing_lows and c < swing_lows[-1]:
            return -1  # Bearish BOS

        if swing_highs and swing_lows:
            mid = (swing_highs[-1] + swing_lows[-1]) / 2.0
            if c > mid and c >= o:
                return 1
            if c < mid and c <= o:
                return -1

        return 1 if (c - o) >= 0 else -1

    def _vote_zscore_sweep(self) -> int:
        """Engine 2: Bollinger Z-Score Mean Reversion + Liquidity Sweep."""
        window = self.curve[-20:]
        if len(window) < 4:
            return -1 if (self.digits and self.digits[-1] >= 5) else 1

        mean = sum(window) / len(window)
        var = sum((x - mean) ** 2 for x in window) / len(window)
        std = math.sqrt(var)
        z = (window[-1] - mean) / std if std > 1e-6 else 0.0

        last_d = self.digits[-1]
        # Liquidity Sweep at extreme digits (9/8 high sweep -> S, 0/1 low sweep -> B)
        if z >= 1.5 or (z >= 0.8 and last_d >= 8):
            return -1
        if z <= -1.5 or (z <= -0.8 and last_d <= 1):
            return 1

        return -1 if z > 0 else 1

    def _vote_ha_ema(self) -> int:
        """Engine 3: Heikin-Ashi Candle + Fast/Slow EMA Slope."""
        if len(self.curve) < 4:
            return 1 if (self.digits and self.digits[-1] >= 5) else -1

        def calc_ema(values: List[float], span: int) -> float:
            alpha = 2.0 / (span + 1.0)
            ema = values[0]
            for v in values[1:]:
                ema = alpha * v + (1.0 - alpha) * ema
            return ema

        fast = calc_ema(self.curve[-25:], 3)
        slow = calc_ema(self.curve[-25:], 8)
        ema_dir = fast - slow

        candles = self._build_candles(size=3)
        ha_dir = 0.0
        if candles:
            ha_open = (candles[0][0] + candles[0][3]) / 2.0
            ha_close = sum(candles[0]) / 4.0
            for o, h, l, c in candles[1:]:
                ha_open = (ha_open + ha_close) / 2.0
                ha_close = (o + h + l + c) / 4.0
            ha_dir = ha_close - ha_open

        combined = ema_dir + 0.5 * ha_dir
        return 1 if combined >= 0 else -1

    def _vote_regime(self) -> int:
        """Engine 4: Transition Matrix (Dragon Continuation vs Ping-Pong Alternation)."""
        recent = self.bs_list[-21:]
        if len(recent) < 3:
            return 1 if (recent and recent[-1] == "B") else -1

        same = 0
        flip = 0
        for i in range(1, len(recent)):
            if recent[i] == recent[i - 1]:
                same += 1
            else:
                flip += 1

        last_val = 1 if recent[-1] == "B" else -1
        return last_val if same >= flip else -last_val

    def _vote_ngram(self) -> int:
        """Engine 5: Recency-Weighted N-Gram Pattern Matcher (4 -> 3 -> 2)."""
        seq = self.bs_list
        n = len(seq)
        for k in (4, 3, 2):
            if n <= k + 1:
                continue
            target = seq[-k:]
            score_b = 0.0
            score_s = 0.0
            for i in range(n - k - 1):
                if seq[i : i + k] == target:
                    recency = (i + 1) / float(n)
                    nxt = seq[i + k]
                    if nxt == "B":
                        score_b += recency
                    else:
                        score_s += recency
            if score_b != score_s:
                return 1 if score_b > score_s else -1

        return 1 if (seq and seq[-1] == "S") else -1

    def _vote_gravity(self) -> int:
        """Engine 6: Digit Gravity (Short & Medium Mean Drift vs 4.5)."""
        if not self.digits:
            return 1
        med = self.digits[-10:]
        short = self.digits[-3:]
        med_drift = sum(d - 4.5 for d in med) / len(med)
        short_drift = sum(d - 4.5 for d in short) / len(short)

        if med_drift > 0.25 and short_drift > 0:
            return 1
        if med_drift < -0.25 and short_drift < 0:
            return -1
        return 1 if (short_drift + 0.4 * med_drift) >= 0 else -1

    def predict(self) -> Tuple[str, int, str]:
        """
        Compute weighted votes across all 6 sub-engines.
        Always returns (side: 'B'|'S', confidence: 50..100, top_engine: str).
        """
        votes = {
            "smc": self._vote_smc(),
            "zscore_sweep": self._vote_zscore_sweep(),
            "ha_ema": self._vote_ha_ema(),
            "regime": self._vote_regime(),
            "ngram": self._vote_ngram(),
            "gravity": self._vote_gravity(),
        }
        self.last_votes = votes

        total_weight = sum(self.weights.values()) or 1.0
        weighted_score = sum(self.weights[k] * votes[k] for k in self.ENGINE_NAMES)

        top_engine = max(self.ENGINE_NAMES, key=lambda k: self.weights[k])
        self.last_top_engine = top_engine

        if weighted_score > 0:
            side = "B"
        elif weighted_score < 0:
            side = "S"
        else:
            side = "B" if votes[top_engine] >= 0 else "S"

        confidence = int(round(50.0 + (abs(weighted_score) / total_weight) * 50.0))
        self.last_pred_side = side
        self.last_confidence = confidence
        return side, confidence, top_engine

    def update_weights(self, actual_bs: str, track_live_stats: bool = True) -> None:
        """Multiplicative Hedge update after actual round outcome is known."""
        if not self.last_votes:
            return
        actual_val = 1 if actual_bs == "B" else -1

        for name, vote in self.last_votes.items():
            if vote == actual_val:
                self.weights[name] = min(3.0, self.weights[name] * 1.15)
            else:
                self.weights[name] = max(0.2, self.weights[name] * 0.85)

        if track_live_stats and self.last_pred_side is not None:
            won = (actual_bs == self.last_pred_side)
            self.total_live_preds += 1
            if won:
                self.total_live_wins += 1
            self.recent_outcomes.append(won)
            if len(self.recent_outcomes) > 50:
                self.recent_outcomes.pop(0)

    def get_winrate_summary(self) -> str:
        if not self.recent_outcomes:
            return "N/A"
        wins = sum(1 for x in self.recent_outcomes if x)
        total = len(self.recent_outcomes)
        pct = (wins / total) * 100.0
        return f"{pct:.1f}% ({wins}/{total})"
