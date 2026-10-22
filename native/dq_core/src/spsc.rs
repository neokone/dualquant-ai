//! Lock-free single-producer single-consumer ring in shared memory (HFT document §3.2).
//!
//! Replaces a loopback socket between two processes on one host (for example an engine
//! publishing snapshots to the portfolio supervisor), in the spirit of Aeron IPC: a file in
//! `/dev/shm` mapped by both processes, fixed-size slots, and two counters on separate cache
//! lines. The producer publishes a slot with a release store of `head`; the consumer frees it
//! with a release store of `tail`. No lock, no system call and no allocation per message.
//!
//! Each role is claimed by one live process (its PID is written with a compare-and-swap), so a
//! second producer or consumer is refused instead of corrupting the ring; the claim of a dead
//! process can be taken over. Every slot carries its length and a checksum of its payload, and a
//! corrupt slot is reported, never returned as data.

use std::fs::{File, OpenOptions};
use std::io;
use std::os::fd::AsRawFd;
use std::path::Path;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

const MAGIC: u64 = 0x4451_5350_5343_0001; // "DQSPSC", layout 1
const HEADER: usize = 256;
const OFF_HEAD: usize = 64; // producer counter, own cache line
const OFF_TAIL: usize = 128; // consumer counter, own cache line
const OFF_PRODUCER: usize = 192;
const OFF_CONSUMER: usize = 196;
const SLOT_META: usize = 8; // u32 length + u32 checksum

#[allow(non_camel_case_types)]
type c_void = core::ffi::c_void;

extern "C" {
    fn mmap(addr: *mut c_void, len: usize, prot: i32, flags: i32, fd: i32, off: i64)
        -> *mut c_void;
    fn munmap(addr: *mut c_void, len: usize) -> i32;
}
const PROT_READ: i32 = 1;
const PROT_WRITE: i32 = 2;
const MAP_SHARED: i32 = 1;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Producer,
    Consumer,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Pop {
    Message(usize),
    Empty,
    BufferTooSmall(usize),
    Corrupt,
}

/// FNV-1a: detects torn or overwritten slots; not a cryptographic digest.
fn checksum(data: &[u8]) -> u32 {
    let mut h: u32 = 0x811c_9dc5;
    for b in data {
        h ^= u32::from(*b);
        h = h.wrapping_mul(0x0100_0193);
    }
    h
}

fn invalid(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, msg.to_owned())
}

fn pid_alive(pid: u32) -> bool {
    Path::new(&format!("/proc/{pid}")).exists()
}

pub struct Ring {
    base: *mut u8,
    len: usize,
    capacity: u64,
    slot: usize,
    max: usize,
    role: Role,
    _file: File,
}

// The mapping is owned by this handle; one handle per role per process is enforced by the claim.
unsafe impl Send for Ring {}

impl Ring {
    /// Create (or reset) a ring: `capacity` slots (a power of two) of up to `max_message` bytes.
    pub fn create(path: &Path, capacity: u64, max_message: usize) -> io::Result<()> {
        if capacity < 2 || !capacity.is_power_of_two() || capacity > 1 << 24 {
            return Err(invalid(
                "capacity must be a power of two between 2 and 2^24",
            ));
        }
        if max_message == 0 || max_message > 1 << 20 {
            return Err(invalid("max_message must be between 1 byte and 1 MiB"));
        }
        let slot = (max_message + SLOT_META + 63) & !63; // whole cache lines
        let len = HEADER + slot * capacity as usize;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(true)
            .open(path)?;
        file.set_len(len as u64)?;
        let base = map(&file, len)?;
        // SAFETY: freshly mapped region of `len` >= HEADER bytes, exclusively ours until return.
        unsafe {
            (base.add(8) as *mut u64).write(capacity);
            (base.add(16) as *mut u64).write(slot as u64);
            (base.add(24) as *mut u64).write(max_message as u64);
            (base as *mut u64).write(MAGIC); // last: a reader never sees a half-written header
            munmap(base.cast(), len);
        }
        file.sync_all()
    }

    /// Map an existing ring and claim one role.
    pub fn open(path: &Path, role: Role) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).open(path)?;
        let len = file.metadata()?.len() as usize;
        if len < HEADER {
            return Err(invalid("file too small for a ring"));
        }
        let base = map(&file, len)?;
        let mut ring = Ring {
            base,
            len,
            capacity: 0,
            slot: 0,
            max: 0,
            role,
            _file: file,
        };
        // SAFETY: the mapping is at least HEADER bytes long (checked above).
        let (magic, capacity, slot, max) = unsafe {
            (
                (base as *const u64).read(),
                (base.add(8) as *const u64).read(),
                (base.add(16) as *const u64).read() as usize,
                (base.add(24) as *const u64).read() as usize,
            )
        };
        if magic != MAGIC {
            return Err(invalid("not a DualQuant ring (bad magic)"));
        }
        let fits = max > 0 && max.checked_add(SLOT_META).is_some_and(|m| m <= slot);
        if !fits || !capacity.is_power_of_two() || HEADER + slot * capacity as usize != len {
            return Err(invalid("ring header does not match the file size"));
        }
        ring.capacity = capacity;
        ring.slot = slot;
        ring.max = max;
        ring.claim()?;
        Ok(ring)
    }

    fn atomic_u64(&self, off: usize) -> &AtomicU64 {
        // SAFETY: offsets are 8-byte aligned inside the header; the page is shared memory that
        // lives as long as `self`.
        unsafe { &*(self.base.add(off) as *const AtomicU64) }
    }

    fn atomic_u32(&self, off: usize) -> &AtomicU32 {
        // SAFETY: as above, 4-byte aligned.
        unsafe { &*(self.base.add(off) as *const AtomicU32) }
    }

    fn owner(&self) -> &AtomicU32 {
        self.atomic_u32(match self.role {
            Role::Producer => OFF_PRODUCER,
            Role::Consumer => OFF_CONSUMER,
        })
    }

    fn claim(&self) -> io::Result<()> {
        let me = std::process::id();
        let owner = self.owner();
        loop {
            let current = owner.load(Ordering::Acquire);
            if current != 0 && current != me && pid_alive(current) {
                return Err(io::Error::new(
                    io::ErrorKind::AddrInUse,
                    format!("{:?} role held by live process {current}", self.role),
                ));
            }
            if current == me {
                return Err(io::Error::new(
                    io::ErrorKind::AddrInUse,
                    "role already open in this process",
                ));
            }
            if owner
                .compare_exchange(current, me, Ordering::AcqRel, Ordering::Acquire)
                .is_ok()
            {
                return Ok(());
            }
        }
    }

    pub fn max_message(&self) -> usize {
        self.max
    }

    pub fn capacity(&self) -> u64 {
        self.capacity
    }

    pub fn len(&self) -> u64 {
        let head = self.atomic_u64(OFF_HEAD).load(Ordering::Acquire);
        let tail = self.atomic_u64(OFF_TAIL).load(Ordering::Acquire);
        head.wrapping_sub(tail)
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    fn slot_ptr(&self, index: u64) -> *mut u8 {
        let i = (index & (self.capacity - 1)) as usize;
        // SAFETY: i < capacity, so the slot lies inside the mapping.
        unsafe { self.base.add(HEADER + i * self.slot) }
    }

    /// Ok(false) when the ring is full (the caller decides: retry, drop or trip).
    pub fn push(&self, data: &[u8]) -> io::Result<bool> {
        if self.role != Role::Producer {
            return Err(invalid("push on a consumer handle"));
        }
        if data.len() > self.max_message() {
            return Err(invalid("message larger than the slot"));
        }
        let head = self.atomic_u64(OFF_HEAD).load(Ordering::Relaxed); // only we write it
        let tail = self.atomic_u64(OFF_TAIL).load(Ordering::Acquire);
        if head.wrapping_sub(tail) >= self.capacity {
            return Ok(false);
        }
        let p = self.slot_ptr(head);
        // SAFETY: the slot is free (head - tail < capacity) and only the producer writes it.
        unsafe {
            (p as *mut u32).write(data.len() as u32);
            (p.add(4) as *mut u32).write(checksum(data));
            std::ptr::copy_nonoverlapping(data.as_ptr(), p.add(SLOT_META), data.len());
        }
        self.atomic_u64(OFF_HEAD)
            .store(head.wrapping_add(1), Ordering::Release);
        Ok(true)
    }

    pub fn pop(&self, out: &mut [u8]) -> io::Result<Pop> {
        if self.role != Role::Consumer {
            return Err(invalid("pop on a producer handle"));
        }
        let tail = self.atomic_u64(OFF_TAIL).load(Ordering::Relaxed); // only we write it
        let head = self.atomic_u64(OFF_HEAD).load(Ordering::Acquire);
        if tail == head {
            return Ok(Pop::Empty);
        }
        if head.wrapping_sub(tail) > self.capacity {
            return Ok(Pop::Corrupt);
        }
        let p = self.slot_ptr(tail);
        // SAFETY: the slot was published by the release store of `head` we acquired.
        let (n, sum) = unsafe {
            (
                (p as *const u32).read() as usize,
                (p.add(4) as *const u32).read(),
            )
        };
        if n > self.max_message() {
            return Ok(Pop::Corrupt);
        }
        if n > out.len() {
            return Ok(Pop::BufferTooSmall(n));
        }
        // SAFETY: n <= max_message, inside the slot.
        unsafe { std::ptr::copy_nonoverlapping(p.add(SLOT_META), out.as_mut_ptr(), n) };
        if checksum(&out[..n]) != sum {
            return Ok(Pop::Corrupt);
        }
        self.atomic_u64(OFF_TAIL)
            .store(tail.wrapping_add(1), Ordering::Release);
        Ok(Pop::Message(n))
    }
}

impl Drop for Ring {
    fn drop(&mut self) {
        let _ = self.owner().compare_exchange(
            std::process::id(),
            0,
            Ordering::AcqRel,
            Ordering::Acquire,
        );
        // SAFETY: base/len come from our own successful mmap.
        unsafe {
            munmap(self.base.cast(), self.len);
        }
    }
}

fn map(file: &File, len: usize) -> io::Result<*mut u8> {
    // SAFETY: mapping a regular file we opened read-write, of exactly `len` bytes.
    let p = unsafe {
        mmap(
            std::ptr::null_mut(),
            len,
            PROT_READ | PROT_WRITE,
            MAP_SHARED,
            file.as_raw_fd(),
            0,
        )
    };
    if p as isize == -1 || p.is_null() {
        return Err(io::Error::last_os_error());
    }
    Ok(p.cast())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::thread;

    fn tmp(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("dq_spsc_{}_{name}", std::process::id()));
        let _ = std::fs::remove_file(&dir);
        dir
    }

    #[test]
    fn roundtrip_full_and_empty() {
        let path = tmp("basic");
        Ring::create(&path, 4, 16).unwrap();
        let p = Ring::open(&path, Role::Producer).unwrap();
        // the consumer claim of this process is refused only for a second consumer
        let c = Ring::open(&path, Role::Consumer).unwrap();
        let mut buf = [0u8; 64];
        assert_eq!(c.pop(&mut buf).unwrap(), Pop::Empty);
        for i in 0..4u8 {
            assert!(p.push(&[i; 3]).unwrap());
        }
        assert!(!p.push(b"x").unwrap()); // full
        assert_eq!(c.pop(&mut buf).unwrap(), Pop::Message(3));
        assert_eq!(&buf[..3], &[0, 0, 0]);
        assert!(p.push(b"late").unwrap());
        assert!(p.push(&[0u8; 17]).is_err()); // beyond max_message, even though the slot has room
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn second_holder_of_a_role_is_refused() {
        let path = tmp("claim");
        Ring::create(&path, 2, 8).unwrap();
        let _p = Ring::open(&path, Role::Producer).unwrap();
        let err = Ring::open(&path, Role::Producer).err().unwrap();
        assert_eq!(err.kind(), io::ErrorKind::AddrInUse);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn corrupt_slot_is_reported_not_returned() {
        let path = tmp("corrupt");
        Ring::create(&path, 2, 8).unwrap();
        let p = Ring::open(&path, Role::Producer).unwrap();
        let c = Ring::open(&path, Role::Consumer).unwrap();
        p.push(b"abc").unwrap();
        unsafe { *p.slot_ptr(0).add(SLOT_META) ^= 0xff };
        let mut buf = [0u8; 8];
        assert_eq!(c.pop(&mut buf).unwrap(), Pop::Corrupt);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn threads_pass_a_million_messages_in_order() {
        let path = tmp("threads");
        Ring::create(&path, 1024, 16).unwrap();
        let p = Ring::open(&path, Role::Producer).unwrap();
        let c = Ring::open(&path, Role::Consumer).unwrap();
        const N: u64 = 1_000_000;
        let producer = thread::spawn(move || {
            for i in 0..N {
                while !p.push(&i.to_le_bytes()).unwrap() {
                    std::hint::spin_loop();
                }
            }
        });
        let mut buf = [0u8; 16];
        let mut expected = 0u64;
        while expected < N {
            match c.pop(&mut buf).unwrap() {
                Pop::Message(8) => {
                    assert_eq!(u64::from_le_bytes(buf[..8].try_into().unwrap()), expected);
                    expected += 1;
                }
                Pop::Empty => std::hint::spin_loop(),
                other => panic!("unexpected {other:?}"),
            }
        }
        producer.join().unwrap();
        let _ = std::fs::remove_file(&path);
    }
}
