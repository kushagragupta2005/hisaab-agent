"""Compatibility metadata for Python environments with older setuptools.

Modern installers read the PEP 621 metadata in pyproject.toml; this keeps the
same package installable in the constrained Python 3.9 environment used for
the replay tests.
"""

from setuptools import find_packages, setup


setup(
    name="hisaab-agent",
    version="0.1.0",
    description="A guarded household-admin agent that prepares actions but never moves money.",
    package_dir={"": "src"},
    packages=find_packages("src"),
    python_requires=">=3.9",
    entry_points={"console_scripts": ["hisaab=hisaab.cli:main"]},
)
