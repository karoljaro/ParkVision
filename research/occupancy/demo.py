"""Connect the local occupancy checkpoints to the engine's recorded demonstration."""

import argparse
import json
from pathlib import Path
import signal

import cv2

from parkvision.demonstration import demonstrate_video

from .models import DEVICE_CHOICES, MODEL_CHOICES, load_models


def load_demonstration_models(assets, device, backend, detector_profile):
    models = load_models(assets, device=device, model=backend)
    if detector_profile == "compact":
        # Faster R-CNN rescales its boxes back to the original image dimensions.
        # The per-slot classifier still receives the full native frame.
        models.detector.transform.min_size = (540,)
        models.detector.transform.max_size = 960
    return models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("video", "annotation", "reference", "output-dir", "assets"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--video-sha256", required=True)
    parser.add_argument("--annotation-sha256", required=True)
    parser.add_argument("--model", choices=MODEL_CHOICES, default="acpds-rcnn")
    parser.add_argument("--device", choices=DEVICE_CHOICES, default="auto")
    parser.add_argument(
        "--detector-profile", choices=("standard", "compact"), default="standard"
    )
    pace = parser.add_mutually_exclusive_group()
    pace.add_argument(
        "--paced",
        dest="unpaced",
        action="store_false",
        default=False,
        help="Follow source PTS (default). End with playback_late if overloaded.",
    )
    pace.add_argument(
        "--unpaced",
        action="store_true",
        help="Process the full recording without waiting for PTS (offline).",
    )
    parser.add_argument(
        "--no-prefetch",
        action="store_true",
        help="Request decoding only when ready to consume the next sample.",
    )
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()

    received_signal = None

    def stop_on_signal(signum, _frame):
        nonlocal received_signal
        if received_signal is None:
            received_signal = signum

    handled = (signal.SIGINT, signal.SIGTERM)
    previous_handlers = {
        signum: signal.signal(signum, stop_on_signal) for signum in handled
    }
    try:
        cv2.setNumThreads(2)
        result = demonstrate_video(
            args.video,
            args.video_sha256,
            args.annotation,
            args.annotation_sha256,
            args.reference,
            args.output_dir,
            lambda: load_demonstration_models(
                args.assets, args.device, args.model, args.detector_profile
            ),
            backend=args.model,
            detector_profile=args.detector_profile,
            pace=not args.unpaced,
            profile=args.profile,
            stop_requested=lambda: received_signal is not None,
            prefetch=not args.no_prefetch,
        )
    except (ImportError, OSError, RuntimeError, ValueError, cv2.error) as exc:
        if received_signal is not None:
            parser.exit(128 + received_signal, f"Demonstration interrupted: {exc}\n")
        parser.exit(1, f"Cannot run demonstration: {exc}\n")
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
    print(json.dumps(result, sort_keys=True))
    if result["status"] == "stopped":
        parser.exit(128 + (received_signal or signal.SIGINT))


if __name__ == "__main__":
    main()
