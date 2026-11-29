# Covariance: DAAL dependency and caller inventory (T0, Windows part)

At pin `10a5e5364` (`dev/gates/pin.toml`); `git diff --name-only 10a5e5364 HEAD -- cpp` is empty, so
every `path:line` also holds at HEAD. Paths are under `cpp/` unless they start with `dev/`,
`examples/`, `samples/` or `makefile`. Abbreviations: `cov/` = `oneapi/dal/algo/covariance/`,
`dcov/` = `daal/src/algorithms/covariance/`, `impl.i` = `dcov/covariance_impl.i`,
`interop/` = `oneapi/dal/backend/interop/`. "Unknown" means not settled by reading the code here
(no build, no run). Purpose: move the dense CPU kernel behind `oneapi::dal` with plain buffers
([ADR 0004](../../../docs/adr/0004-onedal-interfaces-first.md)).

## 1. Call chains

| Path | Chain (each step `path:line`) |
| --- | --- |
| Batch, 1 rank | `cov/compute.hpp:27` -> `cov/detail/compute_ops.hpp:92,105` -> `cov/detail/compute_ops.cpp:34-39` (parameters: `cov/parameters/cpu/compute_parameters.cpp:69-91`) and `:50-56` (`KERNEL_UNIVERSAL_SPMD_CPU`) -> `cov/backend/cpu/compute_kernel_dense.cpp:193-202` -> `call_daal_kernel` `:114-191` -> `interop/common.hpp:53-61` (`dispatch_by_cpu`, `.compute`) -> `CovarianceDenseBatchKernel::compute` `dcov/covariance_dense_batch_impl.i:42-76` -> `impl.i`: `prepareSums` :52-75, `prepareCrossProduct` :77-85, `updateDenseCrossProductAndSums` :705-772, `finalizeCovariance` :870-939 |
| Batch, cov and cor both requested | the whole kernel runs once per matrix: `compute_kernel_dense.cpp:139-154` and `:155-173`; means alone reruns it `:174-189` |
| Batch, SPMD host | `compute_kernel_dense.cpp:198-199` -> `call_daal_spmd_kernel` `:46-112`: local `partial_compute_kernel_cpu` (:55-57), un-center (:74-84), three `allreduce` (:87-89), re-center (:92-102), `finalize_compute_kernel_cpu` (:111); no DAAL distributed kernel |
| Online, partial | `cov/partial_compute.hpp:27` -> `cov/detail/partial_compute_ops.cpp:29-31` (`KERNEL_SINGLE_NODE_CPU`, no parameters) -> `cov/backend/cpu/partial_compute_kernel_dense.cpp:42-111` -> `call_daal_kernel` (:70, :95) -> `CovarianceDenseOnlineKernel::compute` `dcov/covariance_dense_online_impl.i:63-115` -> `updateDenseCrossProductAndSums` (:106) on a fresh partial, `mergeCrossProductAndSums` `impl.i:816-867` (:110) |
| Online, finalize | `cov/finalize_compute.hpp:27` -> `cov/detail/finalize_compute_ops.cpp:29-31` -> `cov/backend/cpu/finalize_compute_kernel_dense.cpp:44-136` -> `interop/common.hpp:73-81` (`.finalizeCompute`) -> `covariance_dense_online_impl.i:117-125` -> `finalizeCovariance` `impl.i:941-961` |
| Online, SPMD | host SPMD finalize not implemented (`cov/BUILD:55`); `online_spmd_tests` are dpc++ only (`cov/BUILD:56-69`) |
| DAAL distributed | `CovarianceDistributedKernel` `dcov/covariance_distributed_impl.i:39-86` (merge :72, finalize :86); container `dcov/covariance_container.h:139,165,187`; reached only from the DAAL public API |
| CSR method | DAAL only: `dcov/covariance_csr_batch_impl.i:41-87`, `dcov/covariance_csr_online_impl.i:56-155`, sparse BLAS `impl.i:775-813`. oneDAL has `method::dense` only (`cov/common.hpp:41-54`) |
| CSR input to oneDAL | accepted today, batch and online (`partial_compute_kernel_dense.cpp:56`; host SPMD goes through it): `compute_ops.hpp:48-54` checks only `has_data`; `convert_to_daal_table` turns a `csr_table` into `host_csr_table_adapter` or a copy (`interop/table_conversion.hpp:285-301,310-312`), a `CSRNumericTable` (`oneapi/dal/table/backend/interop/host_csr_table_adapter.hpp:33`) whose `getBlockOfRows` expands rows to dense blocks (`daal/include/data_management/data/csr_numeric_table.h:878-897`); the dense kernel then runs unchanged. A plain-buffer kernel must keep this path or convert first |
| Kernel selection | `updateDenseCrossProductAndSums` `impl.i:738-766`: non-batched if `p >= maxColsBatched` or (`n <= smallRowsThreshold` and `p >= smallRowsMaxColsBatched`), else batched. `defaultDense` (the only oneDAL method) never reaches the VSL `xcp` path (:742-752, :756-764) |

## 2. DAAL headers and symbols used by the oneDAL covariance CPU backend

| Item | Where used | Defined |
| --- | --- | --- |
| `#include "daal/src/algorithms/covariance/covariance_kernel.h"` | `cov/backend/cpu/compute_kernel_dense.cpp:17`, `partial_compute_kernel_dense.cpp:18`, `finalize_compute_kernel_dense.cpp:20`, `compute_kernel_common.hpp:21` | pulls `src/algorithms/kernel.h`, `data_management/data/numeric_table.h`, `algorithms/algorithm_base_common.h`, `algorithms/covariance/covariance_types.h`, `covariance_hyperparameter_impl.h` (`dcov/covariance_kernel.h:27-31`) |
| `#include <daal/include/services/daal_defines.h>` | `finalize_compute_kernel_dense.cpp:18` | |
| `CovarianceDenseBatchKernel<Float, Method::defaultDense, Cpu>::compute` | `compute_kernel_dense.cpp:42-44`, calls :145, :164, :181 | `dcov/covariance_kernel.h:44-50`; exported instantiation `dcov/covariance_dense_default_batch_fpt_cpu.cpp:36` |
| `CovarianceDenseOnlineKernel<...>::compute`, `::finalizeCompute` | `partial_compute_kernel_dense.cpp:38-40` (:70, :95); `finalize_compute_kernel_dense.cpp:40-42` (:80, :102, :122) | `dcov/covariance_kernel.h:60-69`; exported `dcov/covariance_dense_default_online_fpt_cpu.cpp:36` |
| `daal::algorithms::covariance::Parameter` (`outputMatrixType`, `bias`, `assumeCentered`), `covarianceMatrix`, `correlationMatrix` | `compute_kernel_dense.cpp:123-126,161`; `partial_compute_kernel_dense.cpp:50-52`; `finalize_compute_kernel_dense.cpp:53-56,74,99` | `daal/include/algorithms/covariance/covariance_types.h:260-266`, `:100-104` |
| `covariance::internal::Hyperparameter`, `HyperparameterId` | `compute_kernel_common.hpp:25`; `compute_kernel_common.cpp:22-44` | `dcov/covariance_hyperparameter_impl.h:42-95` (`DAAL_EXPORT` :60) |
| `daal::internal::CpuType`, `to_daal_cpu_type` | template parameter of the three aliases; `interop/common.hpp:27-51` | `interop/common.hpp:20-21` includes `daal/include/services/env_detect.h`, `daal/src/services/cpu_type.h` |
| `interop::call_daal_kernel`, `call_daal_kernel_finalize_compute` | see section 1 | `interop/common.hpp:53-61`, `:73-81` |
| `interop::status_to_exception(daal::services::Status)` | every kernel call; `compute_kernel_common.cpp:41` | `interop/error_converter.hpp:19-24` (includes `services/error_handling.h`, `services/internal/status_to_error_id.h`); `interop/error_converter.cpp:22-254` |
| `convert_to_daal_table<Float>(table)`: input data and finalize inputs; wraps row-major float/double/int32 in `host_homogen_table_adapter`, column-major in `host_soa_table_adapter`, else copies | `compute_kernel_dense.cpp:132`; `partial_compute_kernel_dense.cpp:56`; `finalize_compute_kernel_dense.cpp:63-66` | `interop/table_conversion.hpp:163-184`, `:303-317` |
| `convert_to_daal_homogen_table(array, rows, cols)`: outputs share the `dal::array` memory (`daal_object_owner`) | `compute_kernel_dense.cpp:135,141,157,177`; `partial_compute_kernel_dense.cpp:87-93`; `finalize_compute_kernel_dense.cpp:61,76,95,118` | `interop/table_conversion.hpp:67-94` |
| `copy_to_daal_homogen_table`: copies the previous partial | `partial_compute_kernel_dense.cpp:64-68` | `interop/table_conversion.hpp:96-105` |
| `convert_from_daal_homogen_table`: `getBlockOfRows` read-only, released with the array | `partial_compute_kernel_dense.cpp:77-81,103-107` | `interop/table_conversion.hpp:107-123` (includes `daal/src/data_management/service_numeric_table.h` :21) |
| `backend/dispatcher_cpu.hpp:20` includes `daal/include/services/daal_defines.h` | every user of `dispatch_by_cpu`, transitively | the metric (section 7) counts `dispatcher_cpu.hpp` itself, not files that reach DAAL only through it |
| `daal_check_is_intel_cpu()` and `daal::services::Environment`, `getL2CacheSize()` in the block-size heuristic | `oneapi/dal/detail/parameters/common.cpp:19,48`; `detail/parameters/system_parameters_impl.cpp:21-50` | DAAL services |

## 3. Services the DAAL kernel uses

`impl.i` lines unless noted. Debt (ADR 0004): "shim" = DAAL-only service, a oneDAL-side interface is
added (T3); "body" = the oneDAL-side interface exists but its body calls DAAL (no-regret C++ track);
"interface" = the oneDAL-side header itself includes DAAL.

| Service | DAAL use | Wrapper | oneDAL-side equivalent | DAAL-free | Debt |
| --- | --- | --- | --- | --- | --- |
| BLAS syrk | per row block, beta 1, `BlasInst::xsyrk("U","N")` :403 (inside the TBB reducer); whole centered copy, beta 0, :667 | `daal/src/externals/service_blas.h:112-115,313-314` -> MKL `dsyrk` `service_blas_mkl.h:65-69` / ref `service_blas_ref.h:59`; `xsyrk`, not the sequential `xxsyrk` (`service_blas_mkl.h:71-77`) | `backend/primitives/blas/syrk.hpp:24-41` is SYCL only | no host one | shim |
| BLAS scal | sums from means, non-batched :659 | `service_blas.h:189` | none on host | - | shim |
| LAPACK rscl | means from user sums :642 (`sumDense` only; unreachable from oneDAL) | `service_lapack.h:235` | none | - | only if `sumDense` moves |
| VML | `vSub` centering :646 (non-batched); `vAdd` merge :865; `vInvSqrtI` correlation :903 | `service_math.h:63,65,95-97` (MKL or `service_math_ref.h`) | none on host | - | shim |
| VSL summary stats | `xmeansOnePass` :630 (non-batched `defaultDense`); `xcp` :693 (`singlePassDense` only) | `service_stat.h:47-55`; `service_stat_mkl.h:171-177` | none on host (`backend/primitives/stat/cov.hpp` is SYCL) | - | shim (`xmeansOnePass`) |
| Sparse BLAS | `xcsrmultd`, `xcsrmv` :781-807 (CSR only) | `SpBlasInst` | none | - | stays with CSR |
| Parallel for | `daal::threader_for` :645, :831, :847 | `_daal_threader_for` (`daal/src/threading/threading.h:96,433`) | `detail::threader_for` (`oneapi/dal/detail/threading.hpp:222-225`) -> exported `_onedal_threader_for_with_grain` (:112-115) | header yes; body calls `_daal_threader_for` (`interop/threading.cpp:90-95`) | body |
| Reduce | `daal::static_threader_reduce` :520 (`SumsReducer` :100-238), :550 (`CovarianceReducer` :244-469) | `_daal_static_threader_reduce(size_t, size_t, daal::Reducer&)` `threading.h:114`; C++ `Reducer` with virtual `create`/`update`/`join` :65-88; body `threading.cpp:1082-1095`: `tbb::parallel_deterministic_reduce` with `static_partitioner`, `update(0, n)` on 1 thread | none: oneDAL has int64 value reductions (`threading.hpp:133-156`) and TLS (:158-166) only; static partitioning is not mirrored (:230-238) | - | shim (T3), same partition and join order |
| TLS | not used by dense covariance | | | | no |
| SIMD pragmas | `PRAGMA_OMP_SIMD`, `PRAGMA_VECTOR_ALWAYS` :179-180, :391-392, :832-833, :848-849, :890, :907, :920, :931; `PRAGMA_OMP_SIMD_ARGS(aligned ...)` :219, :440 | `daal/src/services/service_defines.h:125-144` | same macros in `oneapi/dal/backend/common.hpp:29-45` | yes | no |
| Memory | `service_scalable_malloc`/`free` for reducer objects :131-133, :317-319; per-thread `TArrayScalableCalloc` (cross-product `p x p` always; sums p :237, means p and centered block `rows x p` only without `assume_centered`: :282-309, :461-466); `TArray` n x p centered copy, default mode only, :619-620; `TArrayCalloc` online :97, :102; `daal_memcpy_s` :66, :538, :574, :636, :657; `service_memset` :71, :83 | `daal/src/externals/service_memory.h`, `daal/src/services/service_arrays.h` | `dal::array`, `backend/memory.hpp:23-28`; bodies call `daal_malloc`/`daal_memcpy_s` (`detail/memory_impl_host.cpp:19-55`, `backend/memory.cpp:17-28`); no scalable allocator | header yes, body no | body; scratch: the backend and the T3 shim allocate it (plan.md B2) |
| NumericTable access | `ReadRows`/`WriteRows`/`DEFINE_TABLE_BLOCK` :63, :166, :368, :612, :689, :948-952; `covariance_dense_batch_impl.i:55-56`; `covariance_dense_online_impl.i:73-75` | `daal/src/data_management/service_numeric_table.h` | plain buffers from `dal::table` | - | removed, not shimmed |
| CPU dispatch | kernel templated on `CpuType`, one instantiation per ISA (`*_fpt_cpu.cpp:35-36`); ISA-specific default block `getBlockSize<avx512/sve/rv64>` :471-490 | DAAL dispatcher for the DAAL API (`*_fpt_dispatcher.cpp:30`) | `dispatch_by_cpu` (`backend/dispatcher.hpp:335-363`), `detail/cpu.hpp` | header yes; `detail/cpu.cpp:19,24-51` calls DAAL detection; `dispatcher_cpu.hpp:20` includes a DAAL header | body (`cpu.cpp`); interface (`dispatcher_cpu.hpp`) |
| Hyperparameters | 5 ids `dcov/covariance_hyperparameter_impl.h:42-50`; read :715-732; defaults :710-713 | `Hyperparameter::find` | `compute_parameters` (`cov/compute_types.hpp:49-94`, defaults `cov/compute_types.cpp:58-62`); batch values from `compute_parameters.cpp:48-91` and `detail/parameters/common.cpp:42-83`; mapped in `compute_kernel_common.cpp:22-44`. Online uses defaults only (`partial_compute_kernel_dense.cpp:57-58`, `finalize_compute_kernel_dense.cpp:70-71`) | parameters yes; heuristic inputs no (section 2, last row) | body (heuristic inputs) |
| Errors | `services::Status`: `ErrorMemoryAllocationFailed`, `ErrorBufferSizeIntegerOverflow`, `ErrorCovarianceInternal` :514-576; `ErrorMemoryCopyFailedInternal` :74, :540; `ErrorHyperparameterBadValue` :719-731; overflow checks :276, :352, :616, `covariance_dense_online_impl.i:81-82` | `DAAL_CHECK*` | oneDAL exceptions via `status_to_exception` today; `dal::detail::check_mul_overflow` (`compute_kernel_dense.cpp:130`) | yes | no |
| Profiling | `DAAL_PROFILER_TASK*` :55, :80, :497, :608, :734, :874 | `daal/src/services/service_profiler.h` | `ONEDAL_PROFILER_TASK` (`partial_compute_kernel_dense.cpp:47`) | yes | no |

## 4. Other callers that block deleting the DAAL kernel bodies

| Caller | How | Where |
| --- | --- | --- |
| oneDAL PCA, batch (cov method) | builds DAAL public `covariance::Batch<Float, defaultDense>`, sets hyperparameters, passes it to DAAL `PCACorrelationKernel<batch>` | `oneapi/dal/algo/pca/backend/cpu/train_kernel_cov.cpp:53-54,92-121` |
| oneDAL PCA, partial_train | `CovarianceDenseOnlineKernel::compute`, default parameters | `pca/backend/cpu/partial_train_kernel_cov.cpp:44,70,79,103` |
| oneDAL PCA, finalize_train | `CovarianceDenseOnlineKernel::finalizeCompute` | `pca/backend/cpu/finalize_train_kernel_cov.cpp:47,87,100,135` |
| oneDAL PCA, hyperparameters and SPMD | `covariance::internal::Hyperparameter`; same un-center, allreduce logic | `pca/backend/cpu/train_kernel_common.hpp:21,25`, `train_kernel_common.cpp:24`; `train_kernel_cov.cpp:192-215` |
| DAAL PCA batch, online, distributed | `covarianceAlg->computeNoThrow()`; `parameter->covariance` compute and finalize; `Distributed<step2Master>` | `daal/src/algorithms/pca/pca_dense_correlation_batch_impl.i:57-60,97-105`; `pca_dense_correlation_online_impl.i:48-65`; `pca_dense_correlation_distr_step2_impl.i:48-67` |
| DAAL PCA public parameters | default `covariance::Batch`, `Online`, `Distributed` objects | `daal/include/algorithms/pca/pca_types.h:31-33,481-485,529-533,698-702` |
| DAAL EM GMM | public `Parameter` holds a `covariance::BatchImpl`; no call to it found in `daal/src/algorithms/em` | `daal/include/algorithms/em/em_gmm_types.h:30,136,151`; `daal/src/algorithms/em/em_gmm_dense_default_batch_fpt_dispatcher.cpp:46-47` |
| DAAL cordistance | Make dependency only; no source under `daal/src/algorithms/cordistance` names covariance | `makefile.lst:32` (also `:35` pca, `:39` em) |
| Bazel deps on `daal/src/algorithms/covariance:kernel` | | `daal/src/algorithms/em/BUILD:10`, `pca/BUILD:11`, `cov/backend/cpu/BUILD:18`, `cov/backend/gpu/BUILD:20` (no GPU source includes DAAL), `examples/daal/cpp/BUILD:117` |
| Public DAAL classes | `BatchImpl`, `Batch`; `OnlineImpl`, `Online`; `DistributedIface<step1Local/step2Master>`, `Distributed<...>`; `PartialResult`; in `daal.h` | `daal/include/algorithms/covariance/covariance_batch.h:71,170-171`; `covariance_online.h:78,191-192`; `covariance_distributed.h:107-108,132-133,188-189,334-335,359-360,420-421`; `covariance_types.h:182`; `daal/include/daal.h:104-107`, `daal_win.h:116-119` |
| Exported kernel symbols | `template class DAAL_EXPORT Covariance{DenseBatch,DenseOnline}Kernel<...>` with `-fvisibility=hidden` elsewhere (`makefile:138`); `libonedal` calls them across the library boundary; the ABI check suppresses `daal::...::internal` (`.github/.abignore:20-32`) | `dcov/covariance_dense_default_batch_fpt_cpu.cpp:36`, `..._online_fpt_cpu.cpp:36` |
| Shared helpers | `prepareSums`, `mergeCrossProductAndSums`, `finalizeCovariance` serve dense, CSR and distributed | `impl.i:52-75,816-961`; `covariance_csr_batch_impl.i:63,84`; `covariance_csr_online_impl.i:98,155`; `covariance_distributed_impl.i:72,86` |
| Other dense methods | `singlePassDense`, `sumDense` through the same kernels (`xcp`, user sums) | `impl.i:673-702,742-765`; `covariance_container.h:812-837` |
| scikit-learn-intelex | uses `daal::` classes (charter); which covariance classes is unknown here (not in this repository) | |

## 5. Partial-result state

| Field | oneDAL CPU (public `partial_compute_result`) | DAAL public `PartialResult` | Content at the pin |
| --- | --- | --- | --- |
| count | `partial_n_rows`, 1 x 1 table of `Float` (`cov/compute_types.hpp:217-219`; `partial_compute_kernel_dense.cpp:86`) | `nObservations`, `HomogenNumericTable<size_t>` 1 x 1 (`covariance_types.h:78`; `dcov/covariance_partialresult.h:51`) | rows seen; the kernel reads and writes it as the float type (`covariance_dense_online_impl.i:75,79`) |
| sums | `partial_sum`, 1 x p (`compute_types.hpp:235-237`; `partial_compute_kernel_dense.cpp:85,91`) | `sum`, 1 row x p (`covariance_partialresult.h:53`) | column sums; zero with `assume_centered` or a DAAL input flagged `standardScoreNormalized` (`covariance_dense_online_impl.i:71`; sums pass skipped `impl.i:509`, zero-initialized buffer `covariance_dense_online_impl.i:97`) |
| cross-product | `partial_crossproduct`, p x p (`compute_types.hpp:226-228`) | `crossProduct`, p x p (`covariance_partialresult.h:52`) | centered: sum (x - mean)(x - mean)^T (comment `compute_kernel_dense.cpp:69-73`; merge `impl.i:843-856`), both triangles written by the merge (:834-856); raw X^T X with `assume_centered` or a flagged DAAL input |
| GPU (same public type) | `partial_crossproduct` is raw X^T X: `gemm(X^T, X)` of the input (`cov/backend/gpu/misc.hpp:116-133`), merged by plain addition (:215-234), allreduced as is (`finalize_compute_kernel_dense_impl_dpc.cpp:88-97`); sums zero with `assume_centered` (`oneapi/dal/backend/primitives/stat/cov_dpc.cpp:405-406`) | - | differs from CPU only without `assume_centered` |
| PCA | same triple (`oneapi/dal/algo/pca/train_types.hpp:271-283`) | `nObservationsCorrelation`, `crossProductCorrelation`, `sumCorrelation` (`daal/include/algorithms/pca/pca_types.h:98-101`) | copied from the covariance partial (`pca_dense_correlation_online_impl.i:52`) |

The spec states the same CPU semantics (`dev/formal/covariance/spec.md:16-19`, P11 :97-99).

## 6. Tests and examples on this path

| Target or path | Content |
| --- | --- |
| `//cpp/oneapi/dal/algo/covariance:tests` (`cov/BUILD:71-77`) | `:interface_tests` (:36-53): `cov/test/badargs.cpp`, `batch.cpp`, `compute_parameters.cpp`, `online.cpp`, `spmd.cpp`, `fixture.hpp`; `:online_spmd_tests` (:56-69, dpc++ only): `online_spmd.cpp` |
| `//cpp/oneapi/dal/algo/pca:tests` (`oneapi/dal/algo/pca/BUILD:85-92`) | `:interface_tests` (:50-67): `pca/test/badarg.cpp`, `batch.cpp`, `online.cpp`, `overflow.cpp`, `serialization.cpp`, `spmd.cpp`, `train_parameters.cpp`; `:online_spmd_tests` (:70-83); `:backend_tests` (:41-48) has no `srcs`, so `dal_test_suite` creates no test and never uses its `dal_deps` (`dev/bazel/dal.bzl:339`) |
| oneAPI examples | `//examples/oneapi/cpp:covariance`, `:pca` (`examples/oneapi/cpp/BUILD:92-112`, macro `dev/bazel/dal.bzl:416-426`); `examples/oneapi/cpp/source/covariance/` (6 files), `examples/oneapi/dpc/source/covariance/` (6) |
| DAAL examples | `//examples/daal/cpp:covariance`, `:pca` (`examples/daal/cpp/BUILD:276-295`, `dal.bzl:727-737`), `:em` (:111-121); `examples/daal/cpp/source/covariance/` (12: cov and cor, dense and csr, batch, online, distr), `examples/daal/cpp/source/pca/pca_cor_*.cpp` (6) |
| Samples (MPI, CCL; not Bazel tests) | `samples/daal/cpp/mpi/sources/covariance_dense_distributed_mpi.cpp`, `covariance_csr_distributed_mpi.cpp`; `samples/oneapi/cpp/mpi/sources/covariance_distr_mpi.cpp`, `samples/oneapi/cpp/ccl/sources/covariance_distr_ccl.cpp` |
| DAAL unit tests | none for covariance: the DAAL suites are `cpp/daal/src/algorithms/test/BUILD:5` (qsort, dtrees binning) and `cpp/daal/src/threading/test/BUILD:5` (threading, parallel sort) |
| Spec | `x verify covariance` (`dev/formal/covariance/spec.md`) |

## 7. DAAL-include baseline

| Count at `10a5e5364` | Command | Files |
| --- | --- | --- |
| include a `daal/` header or reference `daal::`, `cpp/oneapi/dal` | `git grep -lE '#[[:space:]]*include[[:space:]]*[<"]daal/\|daal::' 10a5e5364 -- cpp/oneapi/dal \| wc -l` | 116 |
| include a `daal/` header | same with `'#[[:space:]]*include[[:space:]]*[<"]daal/'` | 95 |
| reference `daal::` | same with `'daal::'` | 106 |
| repository metric (`dev/gates/xlib/inventory.py:29,59-67`: include roots `daal/ src/ include/ algorithms/ services/ data_management/`, plus bare names only `cpp/daal` has) | `python dev/gates/tools/reuse_inventory.py` (`dev/gates/reuse-inventory.md:183`) | 102 = 101 by the include regex + `oneapi/dal/onedal_dll.rc` (bare `daal_version.h`) |
| `daal/` or `daal::`, `cpp/oneapi/dal/algo/covariance` | first command with `-- cpp/oneapi/dal/algo/covariance` | 5: `backend/cpu/compute_kernel_common.{hpp,cpp}`, `compute_kernel_dense.cpp`, `partial_compute_kernel_dense.cpp`, `finalize_compute_kernel_dense.cpp` |
| repository metric, covariance | | 4 (`compute_kernel_common.cpp` only references `daal::`) |

The 102 recorded by the repository is confirmed; 116 is a wider definition. `budgets.toml` has
no DAAL-include key, set or unset; T0 on Linux adds the budget (T0.md, "Checks activated").

## 8. Contradictions with the plan, and open questions

| # | Plan or charter says | Code at the pin |
| --- | --- | --- |
| C1 | Hot loop is MKL `xsyrk`, so T4 tests plumbing, not Rust SIMD (plan B4; charter "Facts") | `xsyrk` is the only O(n p^2) step, but by default (neither `assume_centered` nor normalized input) the batched path makes two more SIMD passes over the data: a separate deterministic reduce for column sums (`impl.i:509-541`) and centering into a per-thread block before each `xsyrk` (:389-397, enabled by :543). The non-batched path then copies all n x p data centered (:610, :619-648). With `assume_centered` both passes and the copy are skipped. T4 therefore also runs T2-style SIMD loops in the default mode; their time share is unmeasured |
| C2 | Exported `_onedal_threader_*` are the oneDAL-side threading (ADR 0004) | Exported (`threading.hpp:61-172`; `-D__ONEDAL_ENABLE_EXPORT__` `makefile:728,742`), but every body forwards to a `_daal_*` entry point (`interop/threading.cpp:18-201`), and the oneDAL side has no create/update/join reduce and no static partitioning: TLS plus `_onedal_reduce_tls` (`threading.hpp:158-166`) combines per-thread objects whose rows depend on scheduling (section 3) |
| C3 | `_daal_threader_reduce` takes a C++ `daal::Reducer&` and needs a shim (charter, ADR 0004) | Confirmed (`threading.h:65-88,112-114`), but covariance uses the deterministic `_daal_static_threader_reduce` (`threading.cpp:1082-1095`); a shim that changes the partition or join order changes rounding, which plan B4 makes a spec decision |
| C4 | Memory: caller-owned buffers, kernels do not allocate (plan A3) | Scratch by path. Batch accumulates into the caller's cov and mean buffers (`covariance_dense_batch_impl.i:55-59`). Batched update: per reducer instance (one per TBB split, `threading.cpp:1045`) a p x p cross-product, plus p sums, p means and a rows x p centered block in the default mode (`impl.i:237,282-309`). Non-batched update: `xsyrk` writes into the supplied buffer (:667); n x p and p in the default mode only (:619-620). Online `compute` always adds a p x p partial and p sums, also with `assume_centered` (`covariance_dense_online_impl.i:97-104`). Correlation finalize: p (`impl.i:899`). A workspace contract is needed; decided in plan.md B2 |
| C5 | Only `denseUpdateStepBlockSize` named (charter); T4a gate "block-size override honored" | 5 hyperparameters (`covariance_hyperparameter_impl.h:42-50`). The block size takes effect only in single-rank batch on the batched branch: online ignores user parameters (section 3), host SPMD batch calls `partial_compute` without `params` (`compute_kernel_dense.cpp:49,55-57`), and the non-batched branch never reads it (`impl.i:738-747`). The T4a override check must pick a shape that takes the batched branch |
| C6 | T3: `xsyrk` through a DAAL-free shim | The default dense path also needs `xscal`, VML `vSub`, `vAdd`, `vInvSqrtI` and VSL `xmeansOnePass` (section 3) |
| C7 | CPU detection and dispatch are reusable oneDAL-side services (plan A3) | Headers are DAAL-free, bodies are not (`detail/cpu.cpp:19,24-51`); `dispatcher_cpu.hpp:20` includes `daal_defines.h`, so every `dispatch_by_cpu` user reaches a DAAL header that the metric counts only once, for `dispatcher_cpu.hpp` |
| C8 | S4: public symbols identical; DAAL class becomes a thin adapter | The kernel classes are exported symbols (section 4); deleting their bodies changes the export list unless they stay as adapters. They are in `daal::...::internal`, which the upstream ABI check suppresses (`.github/.abignore:20-32`), so the conflict holds only if T0's "public symbols" baseline is the full export list. PCA reaches them directly and through the DAAL public classes, so both-mode tests need PCA too. Decided: thin adapters, full export list (ADR 0004) |
| C9 | Public partial results expose count, sum and cross-product (plan B1) | True, but without `assume_centered` the cross-product is centered on CPU and raw on GPU, and the count is `size_t` (DAAL) versus `Float` (oneDAL) (section 5) |

C1 to C3, C5 to C7 and C9 are reflected in plan.md (B1, B2, B4), the charter, the tracers and the
spec; C4, C8 and Q2 are owner decisions, recorded in plan.md B6.

| # | Open question |
| --- | --- |
| Q1 | Does MKL thread inside the TBB reducer? `impl.i:403` calls `xsyrk`, not the sequential `xxsyrk`. The answer decides which BLAS variant the shim calls |
| Q2 | The `csr_table` input path (section 1) is untested (`git grep -n csr -- cpp/oneapi/dal/algo/covariance/test` finds nothing); is it a supported contract the new kernel must keep? Decided: yes (plan.md B2, spec P14, P15) |
| Q3 | Is CPU/GPU partial-state interchange supported or tested? The states differ (C9) |
| Q4 | A `float32` count is exact only up to 2^24 rows; does the spec accept that? |
| Q5 | Benchmark cells must fix the result options: cov plus cor runs the batch kernel twice (`compute_kernel_dense.cpp:139-173`), cov plus means runs finalize twice (`finalize_compute_kernel_dense.cpp:73-92,115-131`) |