# AGENTS.md - Rust backend (rust/)

## Purpose
Rust CPU kernels for oneDAL, linked into `libonedal_core` behind the C ABI. Built only with the flag of [ADR 0005](../docs/adr/0005-rust-runtime-panic-and-link-model.md): `make ... RUST_BACKEND=yes`, `bazel build --rust_backend=true`; gates `x build --rust`, `x test --rust`. Make then builds into `__work_rust` and `__release_lnx_rust` and refuses a given WORKDIR or RELEASEDIR; directories the user chooses otherwise, flag-off ones or a link between default ones, are the user's responsibility, as upstream treats them, and the gates cover only the default directories.

## Layout
- `rust-toolchain.toml`: the pinned stable toolchain, the one Make, Bazel and `x` accept.
- `ffi/`: the C ABI and the shims over oneDAL services; holds the `unsafe` code. `ffi/src/lib.rs` is the crate root, `ffi/rustc.args` the rustc arguments of both builds (makefile `RUST.obj`, `BUILD` `//rust:onedal_rs`), `ffi/include/onedal_rs.h` the C declarations.
- `kernels/<algo>/`: safe kernel code for one algorithm (from T4a).
- `isa/`: CPU feature dispatch; the strategy is ADR 0006, written at T2.

## Rules for Changes
- Stable Rust only, at the version of `rust-toolchain.toml`. Miri is an optional developer tool on FFI-free kernels.
- Consumers of shipped builds (packages, scikit-learn-intelex) need no Rust toolchain (`x test --rust`; T6).
- `#![no_std]` and no `alloc`: callers own every buffer, kernels do not allocate.
- No third-party crates. Adding one needs an ADR and passes `x check rust_deps`.
- `#![forbid(unsafe_code)]` in `kernels/`. `unsafe` lives in `ffi/` and `isa/`, each with a `// SAFETY:` comment (`x check rust_unsafe`).
- `panic = "abort"` with a specified panic handler; nothing unwinds across the C ABI. Errors cross as status codes (`x check rust_args`).
- The interface is `extern "C"` with `#[repr(C)]` types and plain pointers plus lengths; no Rust types cross it, no `NumericTable`.
- Exported symbols start with `onedal_rs_`, are declared in `ffi/include/onedal_rs.h` and stay hidden in `libonedal_core`: no new public symbols or dependencies (`x build --rust`).
- Threads, BLAS, VML and VSL come only through the C shims over `_onedal_threader_*` and `service_*` (T3); no Rayon, no `std::thread`, no BLAS crate.
- No `target-cpu=native`; ISA-specific code follows ADR 0006.
- `rustfmt` and `clippy` defaults, warnings as errors (run by `x build --rust`); the C side keeps the oneAPI `snake_case`.
- Reordering a reduction changes the numerical contract; record it in `dev/formal/<algo>/spec.md`.

## Zones
`kernels/<algo>/` is yellow until an ADR and a `CODEOWNERS` line promote it to green with complete evidence. `ffi/` and `isa/` stay yellow. Check with `x zone <paths>`.
