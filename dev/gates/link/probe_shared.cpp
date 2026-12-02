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

// Calls the hidden Rust function inside a loaded libonedal_core.so, at the .symtab offset given;
// run by x test --rust (dev/gates/xlib/t1.py). Usage: probe_shared <thread lib> <core lib> <hex offset>.

#include <dlfcn.h>
#include <link.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "onedal_rs.h"

int main(int argc, char** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "usage: %s <thread lib> <core lib> <hex offset>\n", argv[0]);
        return 2;
    }
    // libonedal_core.so binds its threading entry points to libonedal_thread.so at load.
    void* thread = dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL);
    void* core = thread ? dlopen(argv[2], RTLD_NOW | RTLD_LOCAL) : nullptr;
    struct link_map* map = nullptr;
    if (!core || dlinfo(core, RTLD_DI_LINKMAP, &map) != 0) {
        std::fprintf(stderr, "dlopen: %s\n", dlerror());
        return 2;
    }
    const auto address = map->l_addr + std::strtoull(argv[3], nullptr, 16);
    Dl_info info = {};
    if (!dladdr(reinterpret_cast<void*>(address), &info) || std::strcmp(info.dli_fname, map->l_name) != 0) {
        std::fprintf(stderr, "0x%llx is not in %s\n", static_cast<unsigned long long>(address), map->l_name);
        return 2;
    }
    const auto abi_version = reinterpret_cast<uint32_t (*)()>(address);
    const uint32_t version = abi_version();
    std::printf("onedal_rs_abi_version %u in %s\n", static_cast<unsigned>(version), info.dli_fname);
    return version == ONEDAL_RS_ABI_VERSION ? 0 : 1;
}
