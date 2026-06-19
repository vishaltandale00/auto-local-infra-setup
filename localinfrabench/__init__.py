"""Local Infrastructure Benchmark.

A benchmark for measuring an AI system's ability to build infrastructure around
a local network of heterogeneous, containerized environments under varying
conditions — from a single laptop to a complex smart home.
"""

__version__ = "0.1.0"

from .schema import Scenario  # noqa: E402

__all__ = ["Scenario", "__version__"]
