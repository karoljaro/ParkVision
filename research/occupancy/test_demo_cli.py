import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from research.occupancy import demo
from apps.engine.tests.test_demonstration import Model, _make_inputs
from parkvision import demonstration


@pytest.mark.parametrize(
    "profile, expected",
    [("standard", ((800,), 1333)), ("compact", ((540,), 960))],
)
def test_detector_profile_only_changes_detection_resize(monkeypatch, profile, expected):
    transform = SimpleNamespace(min_size=(800,), max_size=1333)
    classifier = object()
    model = SimpleNamespace(
        detector=SimpleNamespace(transform=transform), slot=classifier
    )
    monkeypatch.setattr(demo, "load_models", lambda *args, **kwargs: model)
    result = demo.load_demonstration_models("assets", "cpu", "acpds-rcnn", profile)
    assert result.slot is classifier
    assert (
        result.detector.transform.min_size,
        result.detector.transform.max_size,
    ) == expected


def _command(monkeypatch, inputs, model):
    args = ["demo", "--assets", str(inputs["reference"]), "--unpaced"]
    fields = {
        "output-dir": "directory",
        "video-sha256": "video_sha256",
        "annotation-sha256": "annotation_sha256",
        "video": "video",
        "reference": "reference",
        "annotation": "annotation",
    }
    for option, key in fields.items():
        args.extend([f"--{option}", str(inputs[key])])
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(demo, "load_demonstration_models", model)


def test_cli_reports_exit_one_when_inference_never_succeeds(
    tmp_path, monkeypatch, capsys
):
    class Broken(Model):
        def predict(self, frame, projections):
            raise RuntimeError("failure in controlled model")

    inputs = _make_inputs(tmp_path)
    _command(monkeypatch, inputs, lambda *_: Broken())
    with pytest.raises(SystemExit) as exc:
        demo.main()
    assert exc.value.code == 1
    assert "Three consecutive" in capsys.readouterr().err


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_cli_handles_signal_during_hashing(tmp_path, monkeypatch, capsys, signum):
    inputs = _make_inputs(tmp_path)
    pinned_video = demonstration._pinned_video_identity
    previous_handler = signal.getsignal(signum)

    def trigger_signal(*args):
        signal.raise_signal(signum)
        return pinned_video(*args)

    monkeypatch.setattr(demonstration, "_pinned_video_identity", trigger_signal)
    _command(monkeypatch, inputs, lambda *_: pytest.fail("Loaded model"))
    with pytest.raises(SystemExit) as exc:
        demo.main()
    assert exc.value.code == 128 + signum
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "stopped" and result["successful_inferences"] == 0
    assert signal.getsignal(signum) == previous_handler


@pytest.mark.parametrize(
    "arguments",
    [
        ("-c", "import research.occupancy.rules"),
        ("-c", "import research.occupancy.live_output"),
        ("-m", "research.occupancy.demo", "--help"),
        ("-m", "research.occupancy.live", "--help"),
        ("research/occupancy/observe.py", "--help"),
        ("research/occupancy/replay.py", "--help"),
    ],
)
def test_occupancy_entry_points_do_not_need_pythonpath(arguments):
    environment = {
        key: value for key, value in os.environ.items() if key != "PYTHONPATH"
    }
    result = subprocess.run(
        [sys.executable, *arguments],
        env=environment,
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
