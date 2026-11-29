"""Compatibility entry point for :mod:`parkvision.occupancy.models`."""

import sys

from parkvision.occupancy import models as _implementation

sys.modules[__name__] = _implementation
