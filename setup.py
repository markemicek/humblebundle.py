from setuptools import setup, find_packages
import codecs
import os

here = os.path.abspath(os.path.dirname(__file__))

with codecs.open(os.path.join(here, "README.md"), encoding="utf-8") as fh:
    long_description = "\n" + fh.read()

VERSION = '0.0.30'
DESCRIPTION = 'HumbleBundle.com unofficial web interaction.'
LONG_DESCRIPTION = 'A package that allows you to interact with HumbleBundle.com to pull retrieve data such as bundles, humble choice, etc.'

# Setting up
setup(
    name="humblebundle.py",
    version=VERSION,
    author="ghostapps",
    #author_email="<mail@gmail.com>",
    description=DESCRIPTION,
    long_description_content_type="text/markdown",
    long_description=long_description,
    packages=find_packages(),
    install_requires=['requests'],
    keywords=['python', 'humblebundle', 'games', 'webapi'],
    classifiers=[
        "Development Status :: 1 - Planning",
        "Intended Audience :: Developers",
        "Programming Language :: Python :: 3",
        "Operating System :: Unix",
        "Operating System :: MacOS :: MacOS X",
        "Operating System :: Microsoft :: Windows",
    ]
)