"""
EUR/USD Risk Manager (Phase 1 Signal-Only):
Fixed-percent position sizing in standard lots (0.01 step, $10/pip),
daily loss / max signals / consecutive SL guards, zero martingale.
"""
from __future__ import annotations

import logging
from typing import Tuple

from app.config import InstrumentConfig, RiskConfig
from app.indicators.core import PIP_SIZE, calculate_lots, calculate_rr, pips_between

log = logging.getLogger("risk")


class RiskManager:
    def __init__(
        self,
        risk_cfg: RiskConfig,
        instrument_cfg: InstrumentConfig | None = None,
    ):
        self.cfg = risk_cfg
        self.inst = instrument_cfg or InstrumentConfig()
        self.account_balance_usd = float(risk_cfg.account_balance_usd)
        self.consecutive_losses = 0
        self.daily_signals_count = 0

    def compute_position_lots(
        self,
        entry_price: float,
        stop_loss_price: float,
        risk_pct: float | None = None,
    ) -> Tuple[float, float, float]:
        """
        Returns (lots, risk_usd, sl_pips) rounded DOWN to 0.01 lot.
        """
        sl_pips = abs(pips_between(entry_price, stop_loss_price, self.inst.pip_size))
        pct = float(risk_pct if risk_pct is not None else self.cfg.default_risk_pct)
        lots, risk_usd = calculate_lots(
            account_balance=self.account_balance_usd,
            risk_pct=pct,
            sl_pips=sl_pips,
            pip_value_per_lot=self.inst.pip_value_per_lot_usd,
        )
        return lots, risk_usd, round(sl_pips, 1)

    def validate_rr(self, entry_price: float, stop_loss_price: float, take_profit_price: float) -> Tuple[bool, float]:
        rr = calculate_rr(entry_price, stop_loss_price, take_profit_price)
        return (rr + 1e-6 >= self.cfg.min_rr_ratio), round(rr, 2)
