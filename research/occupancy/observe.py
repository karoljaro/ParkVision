"""Compatibility entry point for :mod:`parkvision.occupancy.observe`."""

import sys

from parkvision.occupancy import observe as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
