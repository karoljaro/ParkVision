"""Compatibility entry point for :mod:`parkvision.occupancy.demo`."""

import sys

from parkvision.occupancy import demo as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
