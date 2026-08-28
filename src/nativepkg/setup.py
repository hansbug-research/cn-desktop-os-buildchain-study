"""就地构建三类扩展。pybind11 与 Cython 由 pip 提供，构建期解析。"""
import sys

from setuptools import Extension, setup

ext = [Extension("nativepkg.cext", ["cext.c"])]

try:
    import pybind11
    ext.append(Extension(
        "nativepkg.pybext", ["pybext.cpp"],
        include_dirs=[pybind11.get_include()],
        language="c++", extra_compile_args=["-std=c++17", "-O2"],
    ))
except ImportError:
    print("WARN pybind11 absent, skip pybext", file=sys.stderr)

try:
    from Cython.Build import cythonize
    cy = cythonize([Extension("nativepkg.cymod", ["cymod.pyx"])],
                   language_level=3, quiet=True)
    ext.extend(cy)
except ImportError:
    print("WARN cython absent, skip cymod", file=sys.stderr)

setup(name="nativepkg", version="0.1.0", packages=["nativepkg"], ext_modules=ext)
