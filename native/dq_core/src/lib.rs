//! DualQuant native hot path (HFT document §3, §7.1): the level-1 pre-trade risk check and a
//! shared-memory SPSC ring, exposed to Python through a small C ABI (`ffi`).

pub mod ffi;
pub mod risk;
pub mod spsc;
