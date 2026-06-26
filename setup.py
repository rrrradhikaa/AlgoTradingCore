"""
setup.py  --  builds the pybind11 extension module `orderbook_core`

Usage
-----
# Build in-place (the .so lands next to setup.py, importable directly)
    python setup.py build_ext --inplace

# Or, if you've installed the project with pip:
    pip install -e .

The compiled module will be named something like:
    orderbook_core.cpython-312-x86_64-linux-gnu.so

After building, verify with:
    python -c "import orderbook_core; print(orderbook_core.__doc__)"

What this file does
-------------------
setup.py is the build script that tells the Python toolchain how to compile
the C++ source files into a shared library Python can import. The key class
here is `pybind11_get_cmake_dir`, but we're using the simpler setuptools
path that compiles directly via the system C++ compiler -- no CMake needed
for just the Python bindings build.

The sources list is: the bindings file + every .cpp from core/src/ *except*
main.cpp (which defines its own main() and would cause a duplicate symbol
linker error if included in the .so).
"""

from setuptools import setup, Extension
import pybind11
import glob
import os

# ── source files ────────────────────────────────────────────────────────────
# All core implementation files.
core_sources = [
    "core/src/orderbook.cpp",
    "core/src/matching_engine.cpp",
    # Note: main.cpp is intentionally excluded.
    # It defines its own main() for standalone smoke-testing and must NOT
    # be compiled into the shared library (duplicate symbol at link time).
]

binding_source = ["core/bindings/py_bindings.cpp"]

# ── include directories ──────────────────────────────────────────────────────
include_dirs = [
    pybind11.get_include(),   # pybind11 headers
    "core/include",           # our own types.h / order.h / orderbook.h etc.
]

# ── compiler flags ───────────────────────────────────────────────────────────
# -O2        : optimise -- the whole point of C++ is speed; don't compile debug
# -std=c++17 : required for std::optional, structured bindings, etc.
# -fvisibility=hidden : pybind11 best practice -- prevents symbol clashes when
#              multiple extension modules are loaded in the same process
import sys

if sys.platform == "win32":
    extra_compile_args = [
        "/O2",
        "/std:c++17",
        "/W4"
    ]
else:
    extra_compile_args = [
        "-O2",
        "-std=c++17",
        "-fvisibility=hidden",
        "-Wall",
        "-Wextra"
    ]

# ── the extension ────────────────────────────────────────────────────────────
ext=Extension(
        "orderbook_core",
        sources=[
            "core/bindings/py_bindings.cpp",
            "core/src/orderbook.cpp",
            "core/src/matching_engine.cpp",
        ],
        include_dirs=[
            pybind11.get_include(),
            "core/include"
        ],
        language="c++",
        extra_compile_args=extra_compile_args
    )


# ── setup ────────────────────────────────────────────────────────────────────
setup(
    name="orderbook_core",
    version="0.1.0",
    description="C++ price-time priority order book and matching engine, "
                "exposed to Python via pybind11.",
    ext_modules=[ext],
    python_requires=">=3.9",
    # No install_requires here for C++ deps -- they're compiled in.
    # Python-side deps live in requirements.txt.
)