#===============================================================================
# Copyright contributors to the oneDAL project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#===============================================================================

# Built against a release tree, as the oneAPI C++ examples are (examples/oneapi/cpp/CMakeLists.txt).
cmake_minimum_required(VERSION 3.5)

set(ONEDAL_USE_DPCPP no)
set(ONEDAL_INTERFACE yes)

project(covariance_bench CXX)

find_package(oneDAL REQUIRED)

add_executable(covariance_bench covariance_bench.cpp)
set_target_properties(covariance_bench PROPERTIES CXX_STANDARD 17 CXX_STANDARD_REQUIRED ON)
target_link_libraries(covariance_bench PRIVATE ${oneDAL_IMPORTED_TARGETS})

# LD_PRELOAD probe of the DAAL kernel instantiation that runs (isa_probe.cpp); not linked into the driver.
add_library(isa_probe SHARED isa_probe.cpp)
target_link_libraries(isa_probe PRIVATE ${CMAKE_DL_LIBS})
