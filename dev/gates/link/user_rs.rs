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

//! A user's own Rust code with the full std runtime (unwinding panics, allocator), which
//! x test --rust links beside libonedal_core.a into one program (dev/gates/xlib/t1.py).

/// The sum of 1 to n, through std's iterators.
// SAFETY: no other symbol of the test program has a `user_rs_` name.
#[unsafe(no_mangle)]
pub extern "C" fn user_rs_sum(n: u64) -> u64 {
    (1..=n).sum()
}

/// 1 if a panic unwinds and is caught inside this library, through std's personality and allocator.
// SAFETY: no other symbol of the test program has a `user_rs_` name.
#[unsafe(no_mangle)]
pub extern "C" fn user_rs_unwinds() -> i32 {
    std::panic::set_hook(Box::new(|_| {}));
    i32::from(std::panic::catch_unwind(|| panic!("caught")).is_err())
}
