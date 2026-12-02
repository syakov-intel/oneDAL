load("@onedal//dev/bazel:rust.bzl", "rust_object")

package(default_visibility = ["//visibility:public"])

exports_files(["rust-toolchain.toml"])

# Make builds the same object from the same files (makefile, RUST_BACKEND).
rust_object(
    name = "onedal_rs",
    crate_root = "ffi/src/lib.rs",
    srcs = glob(["ffi/src/**/*.rs"]),
    args = "ffi/rustc.args",
    object = "onedal_rs.o",
)
