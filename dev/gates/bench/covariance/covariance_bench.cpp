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

// One cell of dense batch covariance through the public oneDAL C++ API; run by dev/gates/xlib/bench.py.
// Prints one JSON line: the time of each timed call, a checksum of the result bytes, threads and peak RSS.

#include <sched.h>
#include <sys/resource.h>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "oneapi/dal/algo/covariance.hpp"
#include "oneapi/dal/detail/policy.hpp"
#include "oneapi/dal/table/homogen.hpp"
#include "oneapi/dal/table/row_accessor.hpp"
#include "services/env_detect.h"

namespace dal = oneapi::dal;
namespace cov = dal::covariance;

namespace {

struct args_t {
    std::int64_t rows = 0;
    std::int64_t cols = 0;
    std::string dtype = "f64";
    std::string isa = "host";
    std::string options = "cov";
    std::uint64_t seed = 1;
    int warmup = 1;
    int iters = 3;
};

std::uint64_t splitmix64(std::uint64_t& state) {
    std::uint64_t z = (state += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

// Uniform [-1, 1) plus a column offset j % 8, so the default (centering) mode has work to do.
template <typename Float>
std::vector<Float> make_data(std::int64_t rows, std::int64_t cols, std::uint64_t seed) {
    std::vector<Float> x(static_cast<std::size_t>(rows * cols));
    std::uint64_t state = seed;
    for (std::int64_t i = 0; i < rows; ++i) {
        for (std::int64_t j = 0; j < cols; ++j) {
            const double u = static_cast<double>(splitmix64(state) >> 11) * 0x1.0p-53;
            x[static_cast<std::size_t>(i * cols + j)] = static_cast<Float>((j % 8) + 2.0 * u - 1.0);
        }
    }
    return x;
}

dal::detail::cpu_extension to_extension(const std::string& isa) {
    using dal::detail::cpu_extension;
    if (isa == "sse2")
        return cpu_extension::sse2;
    if (isa == "avx2")
        return cpu_extension::avx2;
    if (isa == "avx512")
        return cpu_extension::avx512;
    if (isa == "host")
        return dal::detail::detect_top_cpu_extension();
    throw std::invalid_argument("--isa must be sse2, avx2, avx512 or host");
}

template <typename Float>
void checksum(const dal::table& t, std::uint64_t& fnv, double& sum) {
    const auto arr = dal::row_accessor<const Float>(t).pull();
    const auto* bytes = reinterpret_cast<const unsigned char*>(arr.get_data());
    for (std::int64_t i = 0; i < arr.get_count() * std::int64_t(sizeof(Float)); ++i) {
        fnv = (fnv ^ bytes[i]) * 0x100000001B3ull;
    }
    for (std::int64_t i = 0; i < arr.get_count(); ++i) {
        sum += static_cast<double>(arr[i]);
    }
}

// The oneDAL libraries this process mapped (file name libonedal*), so the harness can tell which
// release a run measured; paths are JSON-escaped.
std::string loaded_libraries() {
    std::ifstream maps("/proc/self/maps");
    std::set<std::string> found;
    for (std::string line; std::getline(maps, line);) {
        const auto slash = line.find('/');
        const auto name = line.rfind('/');
        if (slash != std::string::npos && line.compare(name + 1, 9, "libonedal") == 0) {
            found.insert(line.substr(slash));
        }
    }
    std::string out;
    for (const auto& f : found) {
        out += out.empty() ? "\"" : ", \"";
        for (const char c : f) {
            if (c == '"' || c == '\\') {
                out += '\\';
            }
            out += c;
        }
        out += '"';
    }
    return out;
}

template <typename Float>
int run(const args_t& a) {
    const auto data = make_data<Float>(a.rows, a.cols, a.seed);
    const auto table = dal::homogen_table::wrap(data.data(), a.rows, a.cols);
    auto desc = cov::descriptor<Float, cov::method::dense>{};
    if (a.options == "cov") {
        desc.set_result_options(cov::result_options::cov_matrix);
    }
    else if (a.options == "cov_ac") {
        desc.set_result_options(cov::result_options::cov_matrix).set_assume_centered(true);
    }
    else if (a.options == "cor") {
        desc.set_result_options(cov::result_options::cor_matrix);
    }
    else {
        throw std::invalid_argument("--options must be cov, cov_ac or cor");
    }
    dal::detail::host_policy policy;
    policy.set_enabled_cpu_extensions(to_extension(a.isa));

    std::vector<double> times;
    cov::compute_result<> result;
    for (int i = 0; i < a.warmup + a.iters; ++i) {
        const auto t0 = std::chrono::steady_clock::now();
        result = dal::compute(policy, desc, table);
        const auto t1 = std::chrono::steady_clock::now();
        if (i >= a.warmup) {
            times.push_back(std::chrono::duration<double>(t1 - t0).count());
        }
    }
    std::uint64_t fnv = 0xCBF29CE484222325ull;
    double sum = 0.0;
    checksum<Float>(a.options == "cor" ? result.get_cor_matrix() : result.get_cov_matrix(), fnv, sum);

    cpu_set_t mask;
    CPU_ZERO(&mask);
    const int affinity = sched_getaffinity(0, sizeof(mask), &mask) == 0 ? CPU_COUNT(&mask) : -1;
    rusage usage{};
    getrusage(RUSAGE_SELF, &usage);

    std::printf("{\"rows\": %lld, \"cols\": %lld, \"dtype\": \"%s\", \"isa\": \"%s\", \"options\": \"%s\", "
                "\"seed\": %llu, \"enabled_cpu\": %llu, \"top_cpu\": %llu, \"threads\": %zu, "
                "\"affinity\": %d, \"checksum\": \"%016llx\", \"sum\": %.17g, \"maxrss_kib\": %ld, "
                "\"loaded\": [%s], \"times_s\": [",
                static_cast<long long>(a.rows),
                static_cast<long long>(a.cols),
                a.dtype.c_str(),
                a.isa.c_str(),
                a.options.c_str(),
                static_cast<unsigned long long>(a.seed),
                static_cast<unsigned long long>(policy.get_enabled_cpu_extensions()),
                static_cast<unsigned long long>(dal::detail::detect_top_cpu_extension()),
                daal::services::Environment::getInstance()->getNumberOfThreads(),
                affinity,
                static_cast<unsigned long long>(fnv),
                sum,
                usage.ru_maxrss,
                loaded_libraries().c_str());
    for (std::size_t i = 0; i < times.size(); ++i) {
        std::printf("%s%.9g", i ? ", " : "", times[i]);
    }
    std::printf("]}\n");
    return 0;
}

args_t parse(int argc, char** argv) {
    args_t a;
    for (int i = 1; i + 1 < argc; i += 2) {
        const std::string key = argv[i], value = argv[i + 1];
        if (key == "--rows")
            a.rows = std::stoll(value);
        else if (key == "--cols")
            a.cols = std::stoll(value);
        else if (key == "--dtype")
            a.dtype = value;
        else if (key == "--isa")
            a.isa = value;
        else if (key == "--options")
            a.options = value;
        else if (key == "--seed")
            a.seed = std::stoull(value);
        else if (key == "--warmup")
            a.warmup = std::stoi(value);
        else if (key == "--iters")
            a.iters = std::stoi(value);
        else
            throw std::invalid_argument("unknown argument " + key);
    }
    if (argc % 2 == 0 || a.rows < 1 || a.cols < 1 || a.warmup < 0 || a.iters < 1) {
        throw std::invalid_argument("usage: --rows N --cols P [--dtype f32|f64] [--isa ...] [--options ...] "
                                    "[--seed S] [--warmup W] [--iters M]");
    }
    return a;
}

} // namespace

int main(int argc, char** argv) {
    try {
        const args_t a = parse(argc, argv);
        if (a.dtype == "f32")
            return run<float>(a);
        if (a.dtype == "f64")
            return run<double>(a);
        throw std::invalid_argument("--dtype must be f32 or f64");
    }
    catch (const std::exception& e) {
        std::fprintf(stderr, "covariance_bench: %s\n", e.what());
        return 2;
    }
}
