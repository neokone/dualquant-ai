//! Latency of the level-1 risk check, the market-making inventory guard and one ring push +
//! pop, in this process.
//! Run: cargo run --release --example bench

use std::hint::black_box;
use std::time::Instant;

use dq_core::mm::{mm_check, MmLimits, MmState, MM_BUY};
use dq_core::risk::{Account, Limits, Order, RiskCore, SCALE, SIDE_BUY};
use dq_core::spsc::{Ring, Role};

fn percentiles(mut ns: Vec<u64>) -> (u64, u64, u64) {
    ns.sort_unstable();
    let at = |q: f64| ns[((ns.len() as f64 - 1.0) * q) as usize];
    (at(0.5), at(0.99), at(0.999))
}

fn main() {
    let s = SCALE as i64;
    let limits = Limits {
        max_risk_per_position: s / 50,
        max_daily_loss: s / 20,
        max_drawdown: s / 10,
        max_leverage: 5 * s,
        max_open_positions: 1,
        max_consecutive_losses: 4,
        max_notional_usd: 100 * s,
        max_data_staleness_ns: 600_000_000_000,
        max_price_deviation: s / 100,
    };
    let core = RiskCore::new(1, limits).unwrap();
    let order = Order {
        engine: 1,
        side: SIDE_BUY,
        quantity: s / 1000,
        entry_price: 60_000 * s,
        stop_price: 59_500 * s,
        fee_rate: 40_000,
        reference_price: 60_010 * s,
        has_stop: 1,
        has_reference: 1,
        reduces_exposure: 0,
    };
    let account = Account {
        engine: 1,
        open_positions: 0,
        consecutive_losses: 0,
        equity: 100 * s,
        start_of_day_equity: 100 * s,
        peak_equity: 100 * s,
        gross_notional: 0,
        last_data_available_ns: 1_000,
    };
    const N: usize = 1_000_000;
    let start = Instant::now();
    for _ in 0..N {
        black_box(core.check(black_box(&order), black_box(&account), black_box(2_000)));
    }
    let per = start.elapsed().as_nanos() as f64 / N as f64;
    let mut samples = Vec::with_capacity(100_000);
    for _ in 0..100_000 {
        let t = Instant::now();
        black_box(core.check(black_box(&order), black_box(&account), black_box(2_000)));
        samples.push(t.elapsed().as_nanos() as u64);
    }
    let (p50, p99, p999) = percentiles(samples);
    println!("risk check: mean {per:.1} ns over {N}; single-call p50 {p50} ns p99 {p99} ns p99.9 {p999} ns (timer included)");

    let mm_limits = MmLimits {
        max_order_qty: s,
        max_inventory: 10 * s,
        max_notional: 1_000_000 * s,
        collar_bps: 50,
        max_orders_per_window: i64::MAX,
        window_ns: 1_000_000_000,
        kill_inventory: 12 * s,
        kill_drawdown: 50 * s,
    };
    let mut samples = Vec::with_capacity(100_000);
    let start = Instant::now();
    for i in 0..N {
        // a fresh state each call: the guard charges open quantity on acceptance
        let mut st = MmState {
            mid: 60_000 * s,
            equity: 1_000 * s,
            peak_equity: 1_000 * s,
            ..Default::default()
        };
        black_box(mm_check(
            &mm_limits,
            black_box(&mut st),
            MM_BUY,
            60_000 * s,
            s,
            i as i64,
        ));
    }
    let per = start.elapsed().as_nanos() as f64 / N as f64;
    for i in 0..100_000 {
        let mut st = MmState {
            mid: 60_000 * s,
            equity: 1_000 * s,
            peak_equity: 1_000 * s,
            ..Default::default()
        };
        let t = Instant::now();
        black_box(mm_check(
            &mm_limits,
            black_box(&mut st),
            MM_BUY,
            60_000 * s,
            s,
            i as i64,
        ));
        samples.push(t.elapsed().as_nanos() as u64);
    }
    let (p50, p99, p999) = percentiles(samples);
    println!("mm inventory guard: mean {per:.1} ns over {N}; single-call p50 {p50} ns p99 {p99} ns p99.9 {p999} ns (timer included)");

    let path = std::env::temp_dir().join(format!("dq_bench_{}", std::process::id()));
    Ring::create(&path, 1024, 64).unwrap();
    let p = Ring::open(&path, Role::Producer).unwrap();
    let c = Ring::open(&path, Role::Consumer).unwrap();
    let msg = [7u8; 64];
    let mut buf = [0u8; 64];
    let start = Instant::now();
    for _ in 0..N {
        p.push(black_box(&msg)).unwrap();
        black_box(c.pop(&mut buf).unwrap());
    }
    let per = start.elapsed().as_nanos() as f64 / N as f64;
    println!("ring push+pop of 64 bytes, same thread: mean {per:.1} ns over {N}");
    drop((p, c));
    let _ = std::fs::remove_file(&path);
}
