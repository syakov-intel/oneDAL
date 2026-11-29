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

// LD_PRELOAD probe for x bench: libonedal.so reaches the exported DAAL kernel through the PLT, so these
// definitions see which CpuType instantiation runs, print it and forward to libonedal_core's.

#include <dlfcn.h>

#include <cstdio>

namespace {
// x86-64 SysV: the Status returned by value comes as a hidden first pointer; this, then five pointers.
using compute_t = void* (*)(void*, void*, void*, void*, void*, void*, void*);
} // namespace

#define ISA_PROBE(SYMBOL, LABEL)                                                                     \
    extern "C" void* SYMBOL(void* ret, void* self, void* a, void* b, void* c, void* d, void* e) { \
        static const compute_t next = reinterpret_cast<compute_t>(dlsym(RTLD_NEXT, #SYMBOL));     \
        std::fprintf(stderr, "isa_probe: CovarianceDenseBatchKernel<%s>::compute\n", LABEL);        \
        return next(ret, self, a, b, c, d, e);                                                       \
    }

ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIdLNS1_6MethodE0ELNS_8internal7CpuTypeE0EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "double, sse2")
ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIdLNS1_6MethodE0ELNS_8internal7CpuTypeE4EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "double, avx2")
ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIdLNS1_6MethodE0ELNS_8internal7CpuTypeE6EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "double, avx512")
ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIfLNS1_6MethodE0ELNS_8internal7CpuTypeE0EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "float, sse2")
ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIfLNS1_6MethodE0ELNS_8internal7CpuTypeE4EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "float, avx2")
ISA_PROBE(_ZN4daal10algorithms10covariance8internal26CovarianceDenseBatchKernelIfLNS1_6MethodE0ELNS_8internal7CpuTypeE6EE7computeEPNS_15data_management10interface112NumericTableESB_SB_PKNS1_10interface19ParameterEPKNS2_14HyperparameterE,
          "float, avx512")
