"""Compatibility shim for legacy ``python setup.py`` invocations.

All project metadata lives in ``pyproject.toml``; setuptools reads it from
there. This file exists only so ``python setup.py sdist bdist_wheel`` and the
release scripts in this repository keep working. New tooling should use
``python -m build`` instead.
"""

from setuptools import setup

setup()

