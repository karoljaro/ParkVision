"""Compatibility entry point for :mod:`parkvision.occupancy.live`."""

import sys

from parkvision.occupancy import live as _implementation

if __name__ == "__main__":
    _implementation.cli()
else:
    sys.modules[__name__] = _implementation
