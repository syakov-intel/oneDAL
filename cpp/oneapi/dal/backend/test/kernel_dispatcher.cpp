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

#include "oneapi/dal/test/engine/common.hpp"
#include "oneapi/dal/backend/dispatcher.hpp"

namespace oneapi::dal::backend::test {

using dal::detail::cpu_extension;

struct enabled_cpu_extensions_kernel {
    cpu_extension operator()(const context_cpu& ctx) const {
        return ctx.get_enabled_cpu_extensions();
    }
};

template <typename KernelTag, typename Kernel>
auto run_with_enabled_cpu_extensions(cpu_extension extensions) {
    dal::detail::host_policy policy;
    policy.set_enabled_cpu_extensions(extensions);
    return kernel_dispatcher<kernel_spec<KernelTag, Kernel>>{}(policy);
}

TEMPLATE_TEST("CPU kernel dispatchers pass the host policy CPU extensions to the kernel",
              "[dispatcher]",
              single_node_cpu_kernel,
              universal_spmd_cpu_kernel) {
#if defined(TARGET_X86_64)
    const auto extensions = GENERATE(cpu_extension::none,
                                     cpu_extension::sse2,
                                     cpu_extension::avx2,
                                     cpu_extension::avx512);
#elif defined(TARGET_ARM)
    const auto extensions = GENERATE(cpu_extension::none, cpu_extension::sve);
#elif defined(TARGET_RISCV64)
    const auto extensions = GENERATE(cpu_extension::none, cpu_extension::rv64);
#endif
    CAPTURE(extensions);

    const auto passed =
        run_with_enabled_cpu_extensions<TestType, enabled_cpu_extensions_kernel>(extensions);
    REQUIRE(passed == extensions);
}

#if defined(TARGET_X86_64)
struct is_sse2_kernel_selected {
    bool operator()(const context_cpu& ctx) const {
        return dispatch_by_cpu(ctx, [](auto cpu) {
            return std::is_same_v<decltype(cpu), cpu_dispatch_sse2>;
        });
    }
};

TEMPLATE_TEST("CPU kernel dispatchers select the SSE2 kernel if the host policy enables SSE2 only",
              "[dispatcher]",
              single_node_cpu_kernel,
              universal_spmd_cpu_kernel) {
    REQUIRE(
        run_with_enabled_cpu_extensions<TestType, is_sse2_kernel_selected>(cpu_extension::sse2));
}
#endif

} // namespace oneapi::dal::backend::test
