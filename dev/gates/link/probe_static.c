/*******************************************************************************
* Copyright contributors to the oneDAL project
*
* Licensed under the Apache License, Version 2.0 (the "License");
* you may not use this file except in compliance with the License.
* You may obtain a copy of the License at
*
*     http://www.apache.org/licenses/LICENSE-2.0
*
* Unless required by applicable law or agreed to in writing, software
* distributed under the License is distributed on an "AS IS" BASIS,
* WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
* See the License for the specific language governing permissions and
* limitations under the License.
*******************************************************************************/

// Links libonedal_core.a and calls its Rust function; run by x test --rust (dev/gates/xlib/t1.py).

#include <stdio.h>

#include "onedal_rs.h"

int main(void) {
    const uint32_t version = onedal_rs_abi_version();
    printf("onedal_rs_abi_version %u\n", (unsigned)version);
    return version == ONEDAL_RS_ABI_VERSION ? 0 : 1;
}
