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

load(
    "@onedal//dev/bazel/cc:common.bzl",
    onedal_cc_common = "common",
)
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")

def _rust_object_impl(ctx):
    """One object from rustc with the arguments file Make passes, archived for the DAAL libraries as Make
    archives it (ADR 0005): one member of libonedal_core.a, linked into libonedal_core.so as an archive.
    """
    obj = ctx.actions.declare_file(ctx.attr.object)
    ctx.actions.run(
        executable = ctx.file.rustc,
        arguments = ["@" + ctx.file.args.path, "-o", obj.path, ctx.file.crate_root.path],
        inputs = depset(ctx.files.srcs + [ctx.file.args], transitive = [depset(ctx.files.sysroot)]),
        outputs = [obj],
        mnemonic = "Rustc",
        progress_message = "Compiling Rust %{label}",
    )
    cc_toolchain = ctx.toolchains["@bazel_tools//tools/cpp:toolchain_type"].cc
    feature_configuration = cc_common.configure_features(
        ctx = ctx,
        cc_toolchain = cc_toolchain,
        requested_features = ctx.features,
        unsupported_features = ctx.disabled_features,
    )
    _, linking_outputs = cc_common.create_linking_context_from_compilation_outputs(
        name = ctx.label.name,
        actions = ctx.actions,
        cc_toolchain = cc_toolchain,
        feature_configuration = feature_configuration,
        compilation_outputs = cc_common.create_compilation_outputs(
            objects = depset([obj]),
            pic_objects = depset([obj]),
        ),
        disallow_dynamic_library = True,
    )
    library = linking_outputs.library_to_link
    archive = library.pic_static_library or library.static_library
    library_to_link = cc_common.create_library_to_link(
        actions = ctx.actions,
        cc_toolchain = cc_toolchain,
        feature_configuration = feature_configuration,
        static_library = archive,
        pic_static_library = archive,
    )
    linking_context = cc_common.create_linking_context(
        linker_inputs = depset([cc_common.create_linker_input(
            owner = ctx.label,
            libraries = depset([library_to_link]),
        )]),
    )
    module_info = onedal_cc_common.ModuleInfo(
        compilation_context = cc_common.create_compilation_context(),
        tagged_linking_contexts = [onedal_cc_common.create_tagged_linking_context(
            tag = ctx.attr.lib_tag,
            linking_context = linking_context,
        )],
    )
    return [module_info, DefaultInfo(files = depset([obj, archive]))]

_rust_object = rule(
    implementation = _rust_object_impl,
    attrs = {
        "crate_root": attr.label(allow_single_file = [".rs"], mandatory = True),
        "srcs": attr.label_list(allow_files = [".rs"]),
        "args": attr.label(allow_single_file = True, mandatory = True),
        "object": attr.string(mandatory = True),
        "lib_tag": attr.string(default = "daal"),
        "rustc": attr.label(allow_single_file = True, cfg = "exec"),
        "sysroot": attr.label(cfg = "exec"),
    },
    toolchains = ["@bazel_tools//tools/cpp:toolchain_type"],
    fragments = ["cpp"],
)

def rust_object(name, **kwargs):
    """Built only with --rust_backend=true on Linux x86-64; otherwise @rustc is never fetched."""
    _rust_object(
        name = name,
        rustc = select({
            "@config//:rust_backend_enabled": "@rustc//:bin/rustc",
            "//conditions:default": None,
        }),
        sysroot = select({
            "@config//:rust_backend_enabled": "@rustc//:sysroot",
            "//conditions:default": None,
        }),
        target_compatible_with = select({
            "@config//:rust_backend_enabled": ["@platforms//os:linux", "@platforms//cpu:x86_64"],
            "//conditions:default": ["@platforms//:incompatible"],
        }),
        **kwargs
    )
