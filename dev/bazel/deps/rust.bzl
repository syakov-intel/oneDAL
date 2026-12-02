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

load("@onedal//dev/bazel:repos.bzl", "repos")

# The libraries rustc links into the object, and `rustc -vV` for the rest of the toolchain.
_BUILD = """package(default_visibility = ["//visibility:public"])

exports_files(["bin/rustc"])

filegroup(
    name = "sysroot",
    srcs = glob(["lib/rustlib/**"]) + ["version.txt"],
)
"""

def _channel(text):
    for line in text.splitlines():
        if line.startswith("channel = \"") and line.endswith("\""):
            return line[len("channel = \""):-1]
    fail("rust/rust-toolchain.toml: no `channel = \"<version>\"` line")

def _field(text, name):
    for line in text.splitlines():
        if line.startswith(name + ": "):
            return line[len(name) + 2:].strip()
    return ""

def _rust_repo_impl(repo_ctx):
    """The rustc that Make runs (RUSTC or rustc in PATH, RUSTUP_TOOLCHAIN set to the pin), checked against the pin.

    Fetched only when a target needs it, so a build with --rust_backend=false never runs rustc.
    """
    channel = _channel(repo_ctx.read(repo_ctx.attr.toolchain_file))
    rustc = repo_ctx.getenv("RUSTC") or repo_ctx.which("rustc")
    if not rustc:
        fail("--rust_backend=true needs rustc {} (rust/rust-toolchain.toml) in PATH or RUSTC".format(channel))
    env = {"RUSTUP_TOOLCHAIN": channel}
    res = repo_ctx.execute([rustc, "--print", "sysroot"], environment = env)
    if res.return_code != 0:
        fail("{} --print sysroot: {}".format(rustc, res.stderr))
    sysroot = res.stdout.strip()

    # The toolchain's own binary, not a rustup proxy, so that the actions need no environment.
    version = repo_ctx.execute([sysroot + "/bin/rustc", "-vV"])
    release, host = _field(version.stdout, "release"), _field(version.stdout, "host")
    if version.return_code != 0 or release != channel:
        fail("{}/bin/rustc is {}, not the pinned {} (rust/rust-toolchain.toml)".format(
            sysroot,
            release or version.stderr,
            channel,
        ))
    repos.create_symlinks(
        repo_ctx,
        sysroot,
        ["bin/rustc", "lib/rustlib/%{host}/lib/*"],
        substitutions = {"%{host}": host},
    )
    repo_ctx.file("version.txt", version.stdout)
    repo_ctx.file("BUILD", _BUILD)

rust_repo = repository_rule(
    implementation = _rust_repo_impl,
    environ = [
        "PATH",
        "RUSTC",
        "RUSTUP_HOME",
    ],
    attrs = {
        "toolchain_file": attr.label(default = "@onedal//rust:rust-toolchain.toml"),
    },
    local = True,
)
