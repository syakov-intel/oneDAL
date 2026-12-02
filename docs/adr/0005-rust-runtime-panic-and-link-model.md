# 0005. Rust runtime, panic policy and link model

Status: Proposed

## Context
T1 asks whether Rust can live inside `libonedal_core` without its runtime showing (plan.md B2, B4).
At rustc 1.100.1 a `--crate-type=staticlib` archive of a one-function `no_std` crate holds 318
members and 724 defined global symbols, `compiler_builtins` and `DW.ref.rust_eh_personality` among
them; `--emit=obj` with `-Clto=fat -Ccodegen-units=1` gives one object whose only global symbol is
that function and which references no undefined symbol. A `#[no_mangle]` function has default
visibility, so any shared library that links the object would export it; the assembler directive
`.hidden`, from `core::arch::global_asm!`, makes it hidden (`dev/gates/results/T1.json`).

## Decision
- Toolchain: stable Rust at the exact `channel` of `rust/rust-toolchain.toml`, the one source Make,
  Bazel (`dev/bazel/deps/rust.bzl`) and `x` read; each refuses another rustc. An update changes that
  line and passes `x build --rust`, `x test --rust` and review.
- Flag: `RUST_BACKEND=yes` (Make), `--rust_backend=true` (Bazel), off by default. Off, no Rust tool
  runs and the build equals the T0 baseline (S1). On: Linux x86-64 only; Make builds into
  `__work_rust` and `__release_lnx_rust` and refuses a given WORKDIR or RELEASEDIR, so the two
  values share no default output. Directories the user chooses otherwise, flag-off ones or a link
  between default ones, are the user's responsibility, as upstream treats them, and the gates
  cover only the default directories.
  Elsewhere the build stops and the flag stays off, the fallback, until T6 validates the platform.
- Build: rustc without Cargo, crate root `rust/ffi/src/lib.rs`, the arguments of
  `rust/ffi/rustc.args` in both builds: `no_std`, `--emit=obj`, `-Clto=fat`, `-Ccodegen-units=1`,
  `-Cpanic=abort`. The output is one object, `onedal_rs.o`, with the code it uses from core as local
  symbols, so no Rust library is linked and no consumer needs a Rust toolchain.
- Link: the object, archived as `libonedal_rs.a`, is one member of `libonedal_core.a` and is linked
  into `libonedal_core.so`. Until a C++ caller exists, `-u onedal_rs_abi_version` keeps it in the
  shared library, where `--gc-sections` would drop it (`--require-defined` fails with gold and lld).
- Symbols: the C ABI is the functions `rust/ffi/include/onedal_rs.h` declares, prefixed
  `onedal_rs_`, each made hidden in the object by a `.hidden` line. Every shared library's full export
  list stays identical (C8); `libonedal_core.a` gains exactly those functions and the one member. The
  object defines nothing else globally, references no undefined symbol beyond an allowlist (empty,
  `xlib/t1.py`) and holds no runtime name (panic entry, unwinder, personality, allocator shims, std,
  alloc, the fmt and panicking code of core). No new DT_NEEDED or version need.
- Panic: `-Cpanic=abort` and a handler that calls C `abort()`: a panic ends the process and nothing
  unwinds into C or C++. The ABI is `extern "C"` with status codes; a C++ callback that Rust calls
  (T3) must not throw.

## Evidence
- `dev/gates/results/T1.json`, gates `build`, `test` (flag off) and `build-rust`, `test-rust`.
- Checks: `link`, `rust_args`, `rust_deps`, `rust_unsafe`, `rust_format`, `rust_lints`, each with
  fixtures; the consumers in `dev/gates/link/`, one of them a user's own Rust runtime.
- Limits: the rules read the object and the libraries, not every program that links them; the
  object keeps `.eh_frame`, so an unwinder can walk through Rust frames, which only a throwing
  callback would make it do.

## Consequences
- A function the crate needs from `compiler_builtins` (128-bit division, `f128`) or libm, or the
  `abort` of a live panic path, fails the object rule until the allowlist names it with a reason;
  `abort` is in libc, which libonedal_core already needs.
- Kernel crates (T2, T4a) join the same LTO unit; how they compose is decided there.
- Deferred to T6: Windows (COFF has no `.hidden`; `link.exe`), macOS, ARM, RISC-V.

## Supersedes
None.
