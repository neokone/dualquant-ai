//! Level-1 pre-trade risk check (HFT document §7.1), a port of `dualquant.risk.risk_engine`.
//!
//! The Python engine stays the reference: the checks run in the same order and return the same
//! reason, which `tests/integration/test_native_risk.py` verifies on random and boundary orders.
//!
//! Every amount is a fixed-point integer with `SCALE` (10^8) units per unit. Comparisons are
//! cross-multiplied in `i128` instead of divided, so they are exact; any overflow refuses the
//! order with `CheckError` (fail closed), as an exception does in Python. Nothing allocates.

pub const SCALE: i128 = 100_000_000;

#[repr(u32)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    Accepted = 0,
    Halted = 1,
    EngineMismatch = 2,
    InvalidOrder = 3,
    NonPositiveEquity = 4,
    StaleData = 5,
    NoReferencePrice = 6,
    PriceCollar = 7,
    DailyLoss = 8,
    Drawdown = 9,
    ConsecutiveLosses = 10,
    MaxPositions = 11,
    NoExitScenario = 12,
    Notional = 13,
    Leverage = 14,
    PositionRisk = 15,
    CheckError = 16,
}

pub const SIDE_NONE: u32 = 0;
pub const SIDE_BUY: u32 = 1;
pub const SIDE_SELL: u32 = 2;

/// Protected limits; fractions and amounts at `SCALE`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub max_risk_per_position: i64,
    pub max_daily_loss: i64,
    pub max_drawdown: i64,
    pub max_leverage: i64,
    pub max_open_positions: u32,
    pub max_consecutive_losses: u32,
    pub max_notional_usd: i64,
    pub max_data_staleness_ns: i64,
    pub max_price_deviation: i64,
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Order {
    pub engine: u32,
    pub side: u32,
    pub quantity: i64,
    pub entry_price: i64,
    pub stop_price: i64,
    pub fee_rate: i64,
    pub reference_price: i64,
    pub has_stop: u8,
    pub has_reference: u8,
    pub reduces_exposure: u8,
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Account {
    pub engine: u32,
    pub open_positions: u32,
    pub consecutive_losses: u32,
    pub equity: i64,
    pub start_of_day_equity: i64,
    pub peak_equity: i64,
    pub gross_notional: i64,
    pub last_data_available_ns: i64,
}

/// `notional` at SCALE², `planned_loss` at SCALE³ (exact, no rounding).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Verdict {
    pub reason: Reason,
    pub notional: i128,
    pub planned_loss: i128,
}

impl Verdict {
    const fn refuse(reason: Reason) -> Self {
        Self {
            reason,
            notional: 0,
            planned_loss: 0,
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum LimitsError {
    OutOfRange(&'static str),
    Inconsistent(&'static str),
}

const ONE: i64 = SCALE as i64;

fn fraction(v: i64, name: &'static str) -> Result<(), LimitsError> {
    if v > 0 && v <= ONE {
        Ok(())
    } else {
        Err(LimitsError::OutOfRange(name))
    }
}

impl Limits {
    /// Same rules as the Pydantic model `RiskLimits` (bounds and cross-field consistency).
    pub fn validate(&self) -> Result<(), LimitsError> {
        fraction(self.max_risk_per_position, "max_risk_per_position")?;
        fraction(self.max_daily_loss, "max_daily_loss")?;
        fraction(self.max_drawdown, "max_drawdown")?;
        fraction(self.max_price_deviation, "max_price_deviation")?;
        if !(ONE..=125 * ONE).contains(&self.max_leverage) {
            return Err(LimitsError::OutOfRange("max_leverage"));
        }
        if !(1..=1000).contains(&self.max_open_positions) {
            return Err(LimitsError::OutOfRange("max_open_positions"));
        }
        if self.max_consecutive_losses < 1 {
            return Err(LimitsError::OutOfRange("max_consecutive_losses"));
        }
        if self.max_notional_usd <= 0 {
            return Err(LimitsError::OutOfRange("max_notional_usd"));
        }
        if self.max_data_staleness_ns <= 0 {
            return Err(LimitsError::OutOfRange("max_data_staleness_ns"));
        }
        if self.max_risk_per_position > self.max_daily_loss {
            return Err(LimitsError::Inconsistent(
                "max_risk_per_position > max_daily_loss",
            ));
        }
        if self.max_daily_loss > self.max_drawdown {
            return Err(LimitsError::Inconsistent("max_daily_loss > max_drawdown"));
        }
        Ok(())
    }
}

/// One engine's checker. Limits are copied in at construction and never exposed mutably.
pub struct RiskCore {
    engine: u32,
    limits: Limits,
    halted: bool,
}

impl RiskCore {
    pub fn new(engine: u32, limits: Limits) -> Result<Self, LimitsError> {
        limits.validate()?;
        Ok(Self {
            engine,
            limits,
            halted: false,
        })
    }

    pub fn limits(&self) -> &Limits {
        &self.limits
    }

    pub fn halt(&mut self) {
        self.halted = true;
    }

    pub fn check(&self, o: &Order, a: &Account, now_ns: i64) -> Verdict {
        self.checked(o, a, now_ns)
            .unwrap_or(Verdict::refuse(Reason::CheckError))
    }

    #[inline]
    fn checked(&self, o: &Order, a: &Account, now_ns: i64) -> Option<Verdict> {
        let lim = &self.limits;
        let r = |reason| Some(Verdict::refuse(reason));
        if self.halted {
            return r(Reason::Halted);
        }
        if o.engine != self.engine || a.engine != self.engine {
            return r(Reason::EngineMismatch);
        }
        if (o.side != SIDE_BUY && o.side != SIDE_SELL)
            || o.quantity <= 0
            || o.entry_price <= 0
            || o.fee_rate < 0
        {
            return r(Reason::InvalidOrder);
        }
        if a.equity <= 0 || a.start_of_day_equity <= 0 || a.peak_equity <= 0 {
            return r(Reason::NonPositiveEquity);
        }
        let age = i128::from(now_ns) - i128::from(a.last_data_available_ns);
        if age > i128::from(lim.max_data_staleness_ns) || a.last_data_available_ns > now_ns {
            return r(Reason::StaleData);
        }

        let (q, e) = (i128::from(o.quantity), i128::from(o.entry_price));
        let notional = q.checked_mul(e)?; // SCALE²
        if o.reduces_exposure != 0 {
            return Some(Verdict {
                reason: Reason::Accepted,
                notional,
                planned_loss: 0,
            });
        }
        if o.has_reference == 0 || o.reference_price <= 0 {
            return r(Reason::NoReferencePrice);
        }
        let reference = i128::from(o.reference_price);
        // |e - ref| / ref > dev  <=>  |e - ref| * SCALE > dev * ref
        if (e - reference).abs().checked_mul(SCALE)?
            > i128::from(lim.max_price_deviation).checked_mul(reference)?
        {
            return r(Reason::PriceCollar);
        }
        let (eq, sod, peak) = (
            i128::from(a.equity),
            i128::from(a.start_of_day_equity),
            i128::from(a.peak_equity),
        );
        if (sod - eq).checked_mul(SCALE)? >= i128::from(lim.max_daily_loss).checked_mul(sod)? {
            return r(Reason::DailyLoss);
        }
        if (peak - eq).checked_mul(SCALE)? >= i128::from(lim.max_drawdown).checked_mul(peak)? {
            return r(Reason::Drawdown);
        }
        if a.consecutive_losses >= lim.max_consecutive_losses {
            return r(Reason::ConsecutiveLosses);
        }
        if a.open_positions >= lim.max_open_positions {
            return r(Reason::MaxPositions);
        }
        if o.has_stop == 0 || o.stop_price <= 0 {
            return r(Reason::NoExitScenario);
        }
        let stop = i128::from(o.stop_price);
        if (o.side == SIDE_BUY && stop >= e) || (o.side == SIDE_SELL && stop <= e) {
            return r(Reason::NoExitScenario);
        }
        if notional > i128::from(lim.max_notional_usd).checked_mul(SCALE)? {
            return r(Reason::Notional);
        }
        // (gross + notional) / equity > max_leverage, at SCALE²
        let exposure = i128::from(a.gross_notional)
            .checked_mul(SCALE)?
            .checked_add(notional)?;
        if exposure > i128::from(lim.max_leverage).checked_mul(eq)? {
            return r(Reason::Leverage);
        }
        // |e - stop| * q + (notional + stop * q) * fee > max_risk * equity, at SCALE³
        let stop_loss = (e - stop).abs().checked_mul(q)?.checked_mul(SCALE)?;
        let fees = notional
            .checked_add(stop.checked_mul(q)?)?
            .checked_mul(i128::from(o.fee_rate))?;
        let planned_loss = stop_loss.checked_add(fees)?;
        let budget = i128::from(lim.max_risk_per_position)
            .checked_mul(eq)?
            .checked_mul(SCALE)?;
        if planned_loss > budget {
            return r(Reason::PositionRisk);
        }
        Some(Verdict {
            reason: Reason::Accepted,
            notional,
            planned_loss,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const S: i64 = SCALE as i64;

    fn limits() -> Limits {
        Limits {
            max_risk_per_position: S / 50,
            max_daily_loss: S / 20,
            max_drawdown: S / 10,
            max_leverage: 5 * S,
            max_open_positions: 1,
            max_consecutive_losses: 4,
            max_notional_usd: 100 * S,
            max_data_staleness_ns: 600_000_000_000,
            max_price_deviation: S / 100,
        }
    }

    fn order() -> Order {
        Order {
            engine: 1,
            side: SIDE_BUY,
            quantity: S / 1000,
            entry_price: 60_000 * S,
            stop_price: 59_500 * S,
            fee_rate: 40_000, // 0.0004
            reference_price: 60_000 * S,
            has_stop: 1,
            has_reference: 1,
            reduces_exposure: 0,
        }
    }

    fn account() -> Account {
        Account {
            engine: 1,
            open_positions: 0,
            consecutive_losses: 0,
            equity: 100 * S,
            start_of_day_equity: 100 * S,
            peak_equity: 100 * S,
            gross_notional: 0,
            last_data_available_ns: 1_000,
        }
    }

    fn core() -> RiskCore {
        RiskCore::new(1, limits()).unwrap()
    }

    #[test]
    fn accepts_and_reports_exact_amounts() {
        let v = core().check(&order(), &account(), 2_000);
        assert_eq!(v.reason, Reason::Accepted);
        assert_eq!(v.notional, 60 * SCALE * SCALE); // 0.001 * 60000 = 60 USD
                                                    // 0.5 USD at the stop + (60 + 59.5) * 0.0004 = 0.5478 USD
        assert_eq!(v.planned_loss, 5_478 * SCALE * SCALE * SCALE / 10_000);
    }

    #[test]
    fn each_refusal_in_order() {
        let c = core();
        let mut o = order();
        o.reference_price = 59_399 * S; // 601 / 59399 > 1 %
        assert_eq!(c.check(&o, &account(), 2_000).reason, Reason::PriceCollar);
        o.reference_price = 60_000 * S;
        o.stop_price = 60_001 * S;
        assert_eq!(
            c.check(&o, &account(), 2_000).reason,
            Reason::NoExitScenario
        );
        let mut a = account();
        a.equity = 95 * S; // exactly 5 % daily loss: refused (>=)
        assert_eq!(c.check(&order(), &a, 2_000).reason, Reason::DailyLoss);
        assert_eq!(
            c.check(&order(), &account(), 700_000_000_000).reason,
            Reason::StaleData
        );
        assert_eq!(c.check(&order(), &account(), 999).reason, Reason::StaleData);
        let mut big = order();
        big.quantity = S / 500; // 120 USD > 100
        assert_eq!(c.check(&big, &account(), 2_000).reason, Reason::Notional);
    }

    #[test]
    fn exits_skip_reference_and_collar() {
        let mut o = order();
        o.reduces_exposure = 1;
        o.has_reference = 0;
        o.has_stop = 0;
        assert_eq!(core().check(&o, &account(), 2_000).reason, Reason::Accepted);
    }

    #[test]
    fn halt_and_engine_binding() {
        let mut c = core();
        let mut o = order();
        o.engine = 2;
        assert_eq!(
            c.check(&o, &account(), 2_000).reason,
            Reason::EngineMismatch
        );
        c.halt();
        assert_eq!(c.check(&order(), &account(), 2_000).reason, Reason::Halted);
    }

    #[test]
    fn overflow_fails_closed() {
        // a short with an absurd stop: the planned loss exceeds i128, Python would refuse it as
        // RISK_POSITION_LOSS_LIMIT; both refuse, the native core with CheckError
        let mut o = order();
        o.side = SIDE_SELL;
        o.quantity = 1_000_000_000_000;
        o.entry_price = 1;
        o.reference_price = 1;
        o.stop_price = i64::MAX;
        assert_eq!(
            core().check(&o, &account(), 2_000).reason,
            Reason::CheckError
        );
    }

    #[test]
    fn limits_are_validated_like_the_python_model() {
        let mut l = limits();
        l.max_risk_per_position = S / 10; // > daily loss
        assert!(matches!(
            RiskCore::new(1, l),
            Err(LimitsError::Inconsistent(_))
        ));
        let mut l = limits();
        l.max_leverage = S / 2;
        assert_eq!(
            RiskCore::new(1, l).err(),
            Some(LimitsError::OutOfRange("max_leverage"))
        );
    }
}
