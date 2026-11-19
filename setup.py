from setuptools import find_packages, setup

import os
import re

here = os.path.abspath(os.path.dirname(__file__))


def _read(*parts):
    with open(os.path.join(here, *parts), encoding="utf-8") as handle:
        return handle.read()


def _version():
    match = re.search(
        r'__version__\s*=\s*"([^"]+)"',
        _read("humblebundle", "__init__.py"),
    )
    if not match:
        raise RuntimeError("unable to find __version__ in humblebundle/__init__.py")
    return match.group(1)


DESCRIPTION = 'HumbleBundle.com unofficial web interaction.'
LONG_DESCRIPTION = _read("README.md")

# Setting up
setup(
    name="humblebundle.py",
    version=_version(),
    author="ghostapps",
    #author_email="<mail@gmail.com>",
    description=DESCRIPTION,
    long_description=LONG_DESCRIPTION,
    long_description_content_type="text/markdown",
    packages=find_packages(
        exclude=["build", "build.*", "dist", "dist.*", "*.egg-info", "*.egg-info.*"]
    ),
    install_requires=["requests>=2.25"],
    python_requires=">=3.8",
    keywords=['python', 'humblebundle', 'games', 'webapi'],
    project_urls={"Source": "https://github.com/markemicek/humblebundle.py"},
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Programming Language :: Python :: 3",
        "Operating System :: Unix",
        "Operating System :: MacOS :: MacOS X",
        "Operating System :: Microsoft :: Windows",
    ]
)
