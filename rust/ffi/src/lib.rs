//===============================================================================
// Copyright contributors to the oneDAL project
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.
//===============================================================================

//! The C ABI of the Rust backend in `libonedal_core`, declared in `include/onedal_rs.h` (ADR 0005).

#![no_std]

// Hidden in every library that links this object, whatever its callers declare (ADR 0005).
core::arch::global_asm!(".hidden onedal_rs_abi_version");

/// The version of this C ABI; `ONEDAL_RS_ABI_VERSION` in `include/onedal_rs.h` must equal it.
// SAFETY: the `onedal_rs_` prefix is reserved for this crate, so no other symbol has this name.
#[unsafe(no_mangle)]
pub extern "C" fn onedal_rs_abi_version() -> u32 {
    1
}

// SAFETY: `abort` is the C library's, `void abort(void)`, which does not return.
unsafe extern "C" {
    fn abort() -> !;
}

/// A panic ends the process: nothing unwinds into the C caller (`-Cpanic=abort`, ADR 0005).
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // SAFETY: `abort` takes no arguments and touches no Rust state.
    unsafe { abort() }
}
