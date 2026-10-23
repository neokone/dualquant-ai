//! Level-1 inventory guard for market making (HFT document §7.1 and §7.3), mirrored by
//! `dualquant.risk.mm_guard` and cross-checked in `tests/integration/test_mm_guard.py`.
//!
//! A market maker has no stop per order: what can go wrong is inventory. Each quote is refused
//! unless the worst case (position plus every open order on that side plus this one) stays
//! within the limit, the price stays within a collar around the mid, and the order rate stays
//! bounded. The guard is also the autonomous kill switch: a position beyond the kill level or a
//! drawdown beyond its limit halts it, and once halted it refuses everything until a new state
//! is built (a human reset). Amounts are fixed point at `SCALE`; products use `i128`; any
//! overflow refuses (fail closed). Every field is `i64` so callers can share the structs as
//! plain integer arrays (the numba backtest does).

use crate::risk::SCALE;

#[repr(u32)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MmReason {
    Accepted = 0,
    Halted = 1,
    InvalidOrder = 2,
    OrderSize = 3,
    Inventory = 4,
    Notional = 5,
    PriceCollar = 6,
    OrderRate = 7,
    KillInventory = 8,
    KillDrawdown = 9,
    CheckError = 10,
}

pub const MM_BUY: i64 = 1;
pub const MM_SELL: i64 = -1;

/// Protected limits. Quantities and prices at `SCALE`; the collar in basis points.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct MmLimits {
    pub max_order_qty: i64,
    pub max_inventory: i64,
    pub max_notional: i64,
    pub collar_bps: i64,
    pub max_orders_per_window: i64,
    pub window_ns: i64,
    pub kill_inventory: i64,
    pub kill_drawdown: i64,
}

/// Live state, written by the caller on every fill, cancel and book update.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct MmState {
    pub position: i64,
    pub open_buy: i64,
    pub open_sell: i64,
    pub mid: i64,
    pub equity: i64,
    pub peak_equity: i64,
    pub window_start_ns: i64,
    pub orders_in_window: i64,
    pub halted: i64, // 0, or the MmReason that tripped
}

impl MmLimits {
    pub fn valid(&self) -> bool {
        self.max_order_qty > 0
            && self.max_inventory > 0
            && self.max_notional > 0
            && (0..=10_000).contains(&self.collar_bps)
            && self.max_orders_per_window > 0
            && self.window_ns > 0
            && self.kill_inventory >= self.max_inventory
            && self.kill_drawdown > 0
    }
}

/// Kill-switch evaluation on the current state; trips (and latches) `halted`.
pub fn mm_guard(l: &MmLimits, s: &mut MmState) -> MmReason {
    if s.halted != 0 {
        return MmReason::Halted;
    }
    if !l.valid() {
        s.halted = MmReason::CheckError as i64;
        return MmReason::CheckError;
    }
    if (s.position as i128).abs() > l.kill_inventory as i128 {
        s.halted = MmReason::KillInventory as i64;
        return MmReason::KillInventory;
    }
    if s.equity > s.peak_equity {
        s.peak_equity = s.equity;
    }
    if (s.peak_equity as i128) - (s.equity as i128) > l.kill_drawdown as i128 {
        s.halted = MmReason::KillDrawdown as i64;
        return MmReason::KillDrawdown;
    }
    MmReason::Accepted
}

/// Pre-trade check of one new quote; on acceptance the open quantity and the rate window are
/// charged, so the caller only has to release them on cancel or fill.
pub fn mm_check(
    l: &MmLimits,
    s: &mut MmState,
    side: i64,
    price: i64,
    qty: i64,
    now_ns: i64,
) -> MmReason {
    let g = mm_guard(l, s);
    if g != MmReason::Accepted {
        return g;
    }
    if (side != MM_BUY && side != MM_SELL) || price <= 0 || qty <= 0 || s.mid <= 0 {
        return MmReason::InvalidOrder;
    }
    if qty > l.max_order_qty {
        return MmReason::OrderSize;
    }
    let (pos, buy, sell, q) = (
        s.position as i128,
        s.open_buy as i128,
        s.open_sell as i128,
        qty as i128,
    );
    let worst = if side == MM_BUY {
        pos + buy + q
    } else {
        pos - sell - q
    };
    if worst.abs() > l.max_inventory as i128 {
        return MmReason::Inventory;
    }
    // notional = price * qty / SCALE <= max_notional, cross-multiplied
    if (price as i128) * q > (l.max_notional as i128) * SCALE {
        return MmReason::Notional;
    }
    // |price - mid| / mid <= collar_bps / 10^4
    if ((price as i128) - (s.mid as i128)).abs() * 10_000 > (s.mid as i128) * (l.collar_bps as i128)
    {
        return MmReason::PriceCollar;
    }
    if (now_ns as i128) - (s.window_start_ns as i128) >= l.window_ns as i128
        || now_ns < s.window_start_ns
    {
        s.window_start_ns = now_ns;
        s.orders_in_window = 0;
    }
    if s.orders_in_window >= l.max_orders_per_window {
        return MmReason::OrderRate;
    }
    let Some(open) = (if side == MM_BUY {
        s.open_buy
    } else {
        s.open_sell
    })
    .checked_add(qty) else {
        return MmReason::CheckError;
    };
    if side == MM_BUY {
        s.open_buy = open;
    } else {
        s.open_sell = open;
    }
    s.orders_in_window += 1;
    MmReason::Accepted
}

#[cfg(test)]
mod tests {
    use super::*;

    const S: i64 = SCALE as i64;

    fn limits() -> MmLimits {
        MmLimits {
            max_order_qty: S,
            max_inventory: 10 * S,
            max_notional: 100_000 * S,
            collar_bps: 50,
            max_orders_per_window: 100,
            window_ns: 1_000_000_000,
            kill_inventory: 12 * S,
            kill_drawdown: 50 * S,
        }
    }

    fn state() -> MmState {
        MmState {
            mid: 60_000 * S,
            equity: 1_000 * S,
            peak_equity: 1_000 * S,
            ..Default::default()
        }
    }

    #[test]
    fn worst_case_inventory_counts_open_orders() {
        let (l, mut s) = (limits(), state());
        s.position = 8 * S;
        s.open_buy = S;
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, 60_000 * S, S, 1),
            MmReason::Accepted
        );
        assert_eq!(s.open_buy, 2 * S);
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, 60_000 * S, S, 2),
            MmReason::Inventory
        );
        // selling reduces the worst case on the other side
        assert_eq!(
            mm_check(&l, &mut s, MM_SELL, 60_000 * S, S, 3),
            MmReason::Accepted
        );
    }

    #[test]
    fn collar_rate_and_size() {
        let (l, mut s) = (limits(), state());
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, 59_600 * S, S, 1),
            MmReason::PriceCollar
        );
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, 60_000 * S, 2 * S, 1),
            MmReason::OrderSize
        );
        let mut l2 = l;
        l2.max_orders_per_window = 1;
        l2.max_inventory = 100 * S;
        l2.kill_inventory = 100 * S;
        assert_eq!(
            mm_check(&l2, &mut s, MM_BUY, 60_000 * S, S, 10),
            MmReason::Accepted
        );
        assert_eq!(
            mm_check(&l2, &mut s, MM_BUY, 60_000 * S, S, 20),
            MmReason::OrderRate
        );
        assert_eq!(
            mm_check(&l2, &mut s, MM_BUY, 60_000 * S, S, 1_000_000_010),
            MmReason::Accepted
        );
    }

    #[test]
    fn kill_switch_latches() {
        let (l, mut s) = (limits(), state());
        s.position = -13 * S;
        assert_eq!(mm_guard(&l, &mut s), MmReason::KillInventory);
        s.position = 0;
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, 60_000 * S, S, 1),
            MmReason::Halted
        );
        let mut s = state();
        s.equity = 940 * S;
        assert_eq!(mm_guard(&l, &mut s), MmReason::KillDrawdown);
    }

    #[test]
    fn overflow_and_invalid_fail_closed() {
        let (l, mut s) = (limits(), state());
        s.position = i64::MIN;
        assert_eq!(mm_guard(&l, &mut s), MmReason::KillInventory);
        let mut bad = limits();
        bad.kill_inventory = 0;
        assert_eq!(mm_guard(&bad, &mut state()), MmReason::CheckError);
        let mut s = state();
        assert_eq!(
            mm_check(&l, &mut s, 0, 60_000 * S, S, 1),
            MmReason::InvalidOrder
        );
        assert_eq!(
            mm_check(&l, &mut s, MM_BUY, i64::MAX, S, 1),
            MmReason::Notional
        );
    }
}
