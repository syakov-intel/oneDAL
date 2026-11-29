# AGENTS.md - Rust backend (rust/)

## Purpose
Rust CPU kernels for oneDAL, linked into `libonedal_core` behind the C ABI. Nothing here is built before tracer T1 ([dev/rust-migration/tracers/T1.md](../dev/rust-migration/tracers/T1.md)).

## Layout
- `kernels/<algo>/`: safe kernel code for one algorithm.
- `ffi/`: the C ABI and the shims over oneDAL services; holds the `unsafe` code.
- `isa/`: CPU feature dispatch; the strategy is ADR 0006, written at T2.

## Rules for Changes
- Stable Rust only, pinned in the repository (T1). Miri is an optional developer tool on FFI-free kernels.
- Consumers of shipped builds (packages, scikit-learn-intelex) need no Rust toolchain (T1, T6).
- `#![no_std]` and no `alloc`: callers own every buffer, kernels do not allocate.
- No third-party crates. Adding one needs an ADR and passes the dependency allowlist check (T1).
- `#![forbid(unsafe_code)]` in `kernels/`. `unsafe` lives in `ffi/` and `isa/`, and every block has a `// SAFETY:` comment (checked from T1).
- `panic = "abort"` with a specified panic handler; nothing unwinds across the C ABI. Errors cross as status codes.
- The interface is `extern "C"` with `#[repr(C)]` types and plain pointers plus lengths; no Rust types cross it, no `NumericTable`.
- Exported symbols start with `onedal_rs_` and stay hidden in `libonedal_core`: no new public symbols or dependencies (T1).
- Threads, BLAS, VML and VSL come only through the C shims over `_onedal_threader_*` and `service_*` (T3); no Rayon, no `std::thread`, no BLAS crate.
- No `target-cpu=native`; ISA-specific code follows ADR 0006.
- Names follow `rustfmt` and `clippy` defaults; the C side keeps the oneAPI `snake_case`.
- Reordering a reduction changes the numerical contract; record it in `dev/formal/<algo>/spec.md`.

## Zones
`kernels/<algo>/` is yellow until an ADR and a `CODEOWNERS` line promote it to green with complete evidence. `ffi/` and `isa/` stay yellow. Check with `x zone <paths>`.
