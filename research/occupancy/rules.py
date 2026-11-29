"""Compatibility imports for the occupancy experiments and historical replays."""

from parkvision.detection.occupancy_rules import (
    BASELINE_ID,
    assign_vehicles,
    classify,
    intersection_area,
)

__all__ = ("BASELINE_ID", "assign_vehicles", "classify", "intersection_area")
