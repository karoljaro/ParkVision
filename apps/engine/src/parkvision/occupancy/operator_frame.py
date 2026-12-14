"""Optional M7 local preview. Drop work while the previous JPEG is encoding."""
import base64
import hashlib
import json
import os
from pathlib import Path
from threading import Lock, Thread
from time import monotonic

_gate = Lock()
_last = {}


def offer(camera, event, captured, result):
    pin = os.getenv("PARKVISION_PREVIEW_MAP")
    if not pin or monotonic() - _last.get(camera.key, -10) < 1 or not _gate.acquire(False):
        return
    try:
        _last[camera.key] = monotonic()
        Thread(target=_write, args=(camera.key, camera.run_id, camera.spec.setup.projections,
               event, captured, result, pin), daemon=True).start()
    except Exception:
        _gate.release()


def _write(key, run, projections, event, captured, result, pin):
    try:
        import cv2
        import numpy as np
        image = event.frame.image
        h, w = image.shape[:2]
        scale = min(1, 960 / w, 720 / h)
        canvas = cv2.resize(image, (round(w * scale), round(h * scale)))
        for detection in result["detections"]:
            x, y, right, bottom = (round(v * scale) for v in detection["bbox"])
            cv2.rectangle(canvas, (x, y), (right, bottom), (255, 202, 44), 1)
        for projection in projections:
            points = np.int32([(v.x * (w-1) * scale, v.y * (h-1) * scale)
                               for v in projection.polygon.vertices])
            state = result["temporal"].get(projection.parking_slot_id, {})
            color = {"free": (80, 245, 90), "occupied": (50, 60, 255)}.get(
                state.get("state") if state.get("status") == "confirmed" else None, (0, 205, 255))
            cv2.polylines(canvas, [points], True, color, 3)
        ok, data = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if not ok or data.size > 180000:
            return
        record = dict(parking_id=key[0], camera_id=key[1], run_id=run, map_sha256=pin,
                      configuration_sha256=result["configuration_sha256"],
                      captured_at=captured.isoformat(), pts=event.pts_seconds, sequence=event.frame.sequence,
                      image_sha256=result["image_sha256"], jpeg=base64.b64encode(data).decode())
        path = Path("/preview") / hashlib.sha256("\0".join(key).encode()).hexdigest()
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record))
        temp.replace(path)
    except Exception:
        pass  # Preview is best effort, independent of publication.
    finally:
        _gate.release()
