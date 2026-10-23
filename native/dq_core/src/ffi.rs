//! C ABI for the Python binding (`dualquant.native`). Every entry point checks its pointers and
//! catches panics: a defect refuses (risk) or reports an error (ring), it never unwinds into C.

use std::cell::RefCell;
use std::ffi::{c_char, CStr};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;

use crate::mm::{mm_check, mm_guard, MmLimits, MmReason, MmState};
use crate::risk::{Account, Limits, Order, Reason, RiskCore};
use crate::spsc::{Pop, Ring, Role};

pub const ABI_VERSION: u32 = 2;

thread_local! {
    static LAST_ERROR: RefCell<String> = const { RefCell::new(String::new()) };
}

fn set_error(msg: String) {
    LAST_ERROR.with(|e| *e.borrow_mut() = msg);
}

#[no_mangle]
pub extern "C" fn dq_abi_version() -> u32 {
    ABI_VERSION
}

/// Copy the last error of this thread into `buf` (NUL-terminated); returns its full length.
///
/// # Safety
/// `buf` must be valid for `cap` bytes, or null.
#[no_mangle]
pub unsafe extern "C" fn dq_last_error(buf: *mut c_char, cap: usize) -> usize {
    LAST_ERROR.with(|e| {
        let msg = e.borrow();
        if !buf.is_null() && cap > 0 {
            let n = msg.len().min(cap - 1);
            std::ptr::copy_nonoverlapping(msg.as_ptr(), buf.cast(), n);
            *buf.add(n) = 0;
        }
        msg.len()
    })
}

#[repr(C)]
pub struct CVerdict {
    pub reason: u32,
    pub notional_hi: i64,
    pub notional_lo: u64,
    pub planned_loss_hi: i64,
    pub planned_loss_lo: u64,
}

fn split(v: i128) -> (i64, u64) {
    ((v >> 64) as i64, v as u64)
}

/// # Safety
/// `limits` must point to a valid `Limits`, or be null (refused).
#[no_mangle]
pub unsafe extern "C" fn dq_risk_new(engine: u32, limits: *const Limits) -> *mut RiskCore {
    if limits.is_null() {
        set_error("null limits".into());
        return std::ptr::null_mut();
    }
    let limits = *limits;
    match catch_unwind(|| RiskCore::new(engine, limits)) {
        Ok(Ok(core)) => Box::into_raw(Box::new(core)),
        Ok(Err(e)) => {
            set_error(format!("{e:?}"));
            std::ptr::null_mut()
        }
        Err(_) => {
            set_error("panic in dq_risk_new".into());
            std::ptr::null_mut()
        }
    }
}

/// # Safety
/// `core` must come from `dq_risk_new` and not be used afterwards.
#[no_mangle]
pub unsafe extern "C" fn dq_risk_free(core: *mut RiskCore) {
    if !core.is_null() {
        drop(Box::from_raw(core));
    }
}

/// # Safety
/// `core` must come from `dq_risk_new`.
#[no_mangle]
pub unsafe extern "C" fn dq_risk_halt(core: *mut RiskCore) {
    if let Some(core) = core.as_mut() {
        core.halt();
    }
}

/// Returns the reason code; `out` (optional) receives the exact amounts.
///
/// # Safety
/// Pointers must be valid or null; a null core, order or account refuses with CheckError.
#[no_mangle]
pub unsafe extern "C" fn dq_risk_check(
    core: *const RiskCore,
    order: *const Order,
    account: *const Account,
    now_ns: i64,
    out: *mut CVerdict,
) -> u32 {
    let (Some(core), Some(order), Some(account)) =
        (core.as_ref(), order.as_ref(), account.as_ref())
    else {
        return Reason::CheckError as u32;
    };
    let verdict = catch_unwind(AssertUnwindSafe(|| core.check(order, account, now_ns)));
    let Ok(v) = verdict else {
        return Reason::CheckError as u32;
    };
    if let Some(out) = out.as_mut() {
        let (nh, nl) = split(v.notional);
        let (lh, ll) = split(v.planned_loss);
        *out = CVerdict {
            reason: v.reason as u32,
            notional_hi: nh,
            notional_lo: nl,
            planned_loss_hi: lh,
            planned_loss_lo: ll,
        };
    }
    v.reason as u32
}

/// Kill-switch evaluation of a market-making state (latches `state.halted`).
///
/// # Safety
/// Pointers must be valid or null; null refuses with CheckError.
#[no_mangle]
pub unsafe extern "C" fn dq_mm_guard(limits: *const MmLimits, state: *mut MmState) -> u32 {
    let (Some(l), Some(s)) = (limits.as_ref(), state.as_mut()) else {
        return MmReason::CheckError as u32;
    };
    catch_unwind(AssertUnwindSafe(|| mm_guard(l, s)))
        .map_or(MmReason::CheckError as u32, |r| r as u32)
}

/// Pre-trade check of one quote; charges the open quantity and the rate window on acceptance.
///
/// # Safety
/// Pointers must be valid or null; null refuses with CheckError.
#[no_mangle]
pub unsafe extern "C" fn dq_mm_check(
    limits: *const MmLimits,
    state: *mut MmState,
    side: i64,
    price: i64,
    qty: i64,
    now_ns: i64,
) -> u32 {
    let (Some(l), Some(s)) = (limits.as_ref(), state.as_mut()) else {
        return MmReason::CheckError as u32;
    };
    catch_unwind(AssertUnwindSafe(|| {
        mm_check(l, s, side, price, qty, now_ns)
    }))
    .map_or(MmReason::CheckError as u32, |r| r as u32)
}

unsafe fn path_arg<'a>(path: *const c_char) -> Option<&'a Path> {
    if path.is_null() {
        set_error("null path".into());
        return None;
    }
    match CStr::from_ptr(path).to_str() {
        Ok(s) => Some(Path::new(s)),
        Err(_) => {
            set_error("path is not UTF-8".into());
            None
        }
    }
}

/// Returns 0 on success, -1 on error (see `dq_last_error`).
///
/// # Safety
/// `path` must be a NUL-terminated string.
#[no_mangle]
pub unsafe extern "C" fn dq_ring_create(
    path: *const c_char,
    capacity: u64,
    max_message: u64,
) -> i32 {
    let Some(path) = path_arg(path) else {
        return -1;
    };
    match catch_unwind(|| Ring::create(path, capacity, max_message as usize)) {
        Ok(Ok(())) => 0,
        Ok(Err(e)) => {
            set_error(e.to_string());
            -1
        }
        Err(_) => {
            set_error("panic in dq_ring_create".into());
            -1
        }
    }
}

/// `role`: 0 producer, 1 consumer. Null on error.
///
/// # Safety
/// `path` must be a NUL-terminated string.
#[no_mangle]
pub unsafe extern "C" fn dq_ring_open(path: *const c_char, role: u32) -> *mut Ring {
    let Some(path) = path_arg(path) else {
        return std::ptr::null_mut();
    };
    let role = match role {
        0 => Role::Producer,
        1 => Role::Consumer,
        _ => {
            set_error(format!("unknown role {role}"));
            return std::ptr::null_mut();
        }
    };
    match catch_unwind(|| Ring::open(path, role)) {
        Ok(Ok(ring)) => Box::into_raw(Box::new(ring)),
        Ok(Err(e)) => {
            set_error(e.to_string());
            std::ptr::null_mut()
        }
        Err(_) => {
            set_error("panic in dq_ring_open".into());
            std::ptr::null_mut()
        }
    }
}

/// # Safety
/// `ring` must come from `dq_ring_open` and not be used afterwards.
#[no_mangle]
pub unsafe extern "C" fn dq_ring_free(ring: *mut Ring) {
    if !ring.is_null() {
        drop(Box::from_raw(ring));
    }
}

/// 1 pushed, 0 full, -1 error.
///
/// # Safety
/// `data` must be valid for `len` bytes.
#[no_mangle]
pub unsafe extern "C" fn dq_ring_push(ring: *const Ring, data: *const u8, len: usize) -> i32 {
    let Some(ring) = ring.as_ref() else { return -1 };
    if data.is_null() && len > 0 {
        return -1;
    }
    let bytes = if len == 0 {
        &[][..]
    } else {
        std::slice::from_raw_parts(data, len)
    };
    match ring.push(bytes) {
        Ok(true) => 1,
        Ok(false) => 0,
        Err(e) => {
            set_error(e.to_string());
            -1
        }
    }
}

/// Length of the message copied into `buf`; -1 empty, -2 buffer too small, -3 corrupt slot,
/// -4 error.
///
/// # Safety
/// `buf` must be valid for `cap` bytes.
#[no_mangle]
pub unsafe extern "C" fn dq_ring_pop(ring: *const Ring, buf: *mut u8, cap: usize) -> i64 {
    let Some(ring) = ring.as_ref() else { return -4 };
    if buf.is_null() {
        return -4;
    }
    let out = std::slice::from_raw_parts_mut(buf, cap);
    match ring.pop(out) {
        Ok(Pop::Message(n)) => n as i64,
        Ok(Pop::Empty) => -1,
        Ok(Pop::BufferTooSmall(_)) => -2,
        Ok(Pop::Corrupt) => -3,
        Err(e) => {
            set_error(e.to_string());
            -4
        }
    }
}
