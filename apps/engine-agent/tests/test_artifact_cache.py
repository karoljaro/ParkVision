"""Cache boundary, shared budget and real interrupted filesystem installations."""

import copy
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import multiprocessing
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from parkvision_agent import integration_pb2 as p
from parkvision_agent.artifact_cache import CACHE_LIMIT
from parkvision_agent.configuration_reconcile import install
from parkvision_agent.config import load_unit
from parkvision_agent.files import SafetyError
import test_configuration_reconcile as fixtures


def size(root):
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def request(package):
    return p.Command(fencing_generation=7, configuration=p.ConfigurationTarget(
        deployment_id="synthetic-cache-test", configuration_revision=2,
        package_sha256=sha256(package.SerializeToString()).digest()))


def install_worker(state, profile, package_wire, gate, results):
    package = p.ConfigurationPackage.FromString(package_wire)
    try:
        gate.wait(timeout=10)
        unit = install(state, profile, package, request(package))
        results.put(("ok", unit.manifest_hash))
    except Exception as error:
        results.put(("error", str(error)))


def interrupted_worker(state, profile, package_wire, ready, hold):
    package = p.ConfigurationPackage.FromString(package_wire)

    def pause_before_rename(source, destination):
        ready.put((str(source), size(Path(state) / "deployments")))
        hold.wait(30)
        raise OSError("test did not terminate the paused writer")

    with patch("parkvision_agent.artifact_cache.os.replace", side_effect=pause_before_rename):
        install(state, profile, package, request(package))


class CacheQuota(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.Packages("test_selects_geometry_and_keeps_source_executable_local")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.state = self.root / "state"
        self.cache = self.state / "deployments"

    def apply(self, package=None, state=None):
        package = package if package is not None else self.fixture.package
        return install(state or self.state, self.fixture.profile, package, request(package))

    def measure(self, package=None):
        # Equal-length state names keep serialized absolute path sizes identical.
        trial = self.root / "trial"
        try:
            self.apply(package, trial)
            return size(trial / "deployments")
        finally:
            shutil.rmtree(trial)

    def fill(self, amount):
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.cache / "synthetic-sparse-reservation").open("wb") as stream:
            stream.truncate(amount)

    def snapshot(self):
        return {str(path.relative_to(self.cache)): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in self.cache.rglob("*") if path.is_file()
                and path.name not in {"synthetic-sparse-reservation", ".cache.lock"}}

    def second_package(self):
        package = copy.deepcopy(self.fixture.package)
        spatial = json.loads(package.map_utf8)
        spatial["revision"] += 1
        package.map.revision = spatial["revision"]
        package.map_utf8 = json.dumps(spatial).encode()
        package.map.sha256 = sha256(package.map_utf8).digest()
        return package

    def test_original_exact_limit_rejected_without_writes(self):
        self.fill(CACHE_LIMIT)
        with self.assertRaisesRegex(SafetyError, "configuration_artifact_quota"):
            self.apply()
        self.assertEqual(size(self.cache), CACHE_LIMIT)
        self.assertEqual(self.snapshot(), {})

    def test_full_plan_below_limit_rejects_before_any_payload_write(self):
        needed = self.measure()
        self.fill(CACHE_LIMIT - needed + 1)
        before = size(self.cache)
        with self.assertRaisesRegex(SafetyError, "configuration_artifact_quota"):
            self.apply()
        self.assertEqual(size(self.cache), before)
        self.assertEqual(self.snapshot(), {})

    def test_exact_fit_and_retry_at_limit_preserve_immutable_files(self):
        self.fill(CACHE_LIMIT - self.measure())
        import os
        original_replace = os.replace
        peaks = []
        def observe_rename(source, destination):
            peaks.append(size(self.cache))
            self.assertLessEqual(peaks[-1], CACHE_LIMIT)
            original_replace(source, destination)
        with patch("parkvision_agent.artifact_cache.os.replace", side_effect=observe_rename):
            unit = self.apply()
        self.assertEqual(max(peaks), CACHE_LIMIT)
        self.assertEqual(size(self.cache), CACHE_LIMIT)
        before = self.snapshot()
        self.assertEqual(self.apply().manifest_hash, unit.manifest_hash)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(size(self.cache), CACHE_LIMIT)

    def test_copied_labelme_reference_is_reserved_and_installed(self):
        import cv2
        import numpy as np
        from parkvision.labelme_configuration import load_labelme_configuration

        fixture = self.fixture
        approved = json.loads(fixture.package.cameras[0].configuration_utf8)
        camera = next(c for c in approved["cameras"] if c["id"] == fixture.camera)
        width, height = camera["image_width"], camera["image_height"]
        image = self.root / "reference.png"
        self.assertTrue(cv2.imwrite(str(image), np.full((height, width, 3), 100, np.uint8)))
        image_raw = image.read_bytes()
        reference = {"path": str(image), "sha256": sha256(image_raw).hexdigest()}
        fixture.manifest["cameras"][0]["reference"] = reference
        fixture.profile.manifest.write_bytes(json.dumps(fixture.manifest).encode())
        fixture.profile = load_unit(dict(parking_id=fixture.parking,
            manifest={"path": str(fixture.profile.manifest),
                      "sha256": sha256(fixture.profile.manifest.read_bytes()).hexdigest()},
            engine_python=fixture.profile.engine_python))
        annotation = dict(version="5.9.1", flags={}, imagePath="reference.png", imageData=None,
            imageWidth=width, imageHeight=height,
            parkvision=dict(task="parking-slot-setup", parking_id=fixture.parking,
                parking_name="Synthetic cache fixture", camera_id=fixture.camera,
                camera_name="Synthetic camera", revision=1, image_sha256=reference["sha256"]),
            shapes=[dict(label=row["parking_slot_id"], description="", group_id=None,
                shape_type="polygon", flags={}, points=[[v["x"]*(width-1), v["y"]*(height-1)]
                for v in row["polygon"]]) for row in approved["projections"]
                if row["camera_id"] == fixture.camera])
        raw = json.dumps(annotation).encode()
        package = fixture.package
        package.source_profile_sha256 = bytes.fromhex(fixture.profile.manifest_hash)
        package.cameras[0].configuration_kind = "labelme"
        package.cameras[0].configuration_utf8 = raw
        package.cameras[0].configuration.sha256 = sha256(raw).digest()
        spatial = json.loads(package.map_utf8)
        spatial["cameras"][0]["configuration_sha256"] = sha256(raw).hexdigest()
        package.map_utf8 = json.dumps(spatial).encode()
        package.map.sha256 = sha256(package.map_utf8).digest()
        needed = self.measure()
        self.fill(CACHE_LIMIT - (needed - len(image_raw)))
        with self.assertRaisesRegex(SafetyError, "configuration_artifact_quota"):
            self.apply()
        self.assertEqual(self.snapshot(), {})
        self.fill(CACHE_LIMIT - needed)
        unit = self.apply()
        manifest = json.loads(unit.manifest.read_bytes())
        installed = manifest["cameras"][0]
        self.assertEqual(Path(installed["reference"]["path"]).read_bytes(), image_raw)
        loaded = load_labelme_configuration(Path(installed["configuration"]["path"]),
            Path(installed["reference"]["path"]), reviewed_annotation_sha256=sha256(raw).hexdigest())
        self.assertEqual(loaded.parking.id, fixture.parking)
        self.assertEqual(size(self.cache), CACHE_LIMIT)

    def test_threads_compete_for_one_shared_budget(self):
        import threading
        packages = [self.fixture.package, self.second_package()]
        self.fill(CACHE_LIMIT - max(self.measure(package) for package in packages))
        gate = threading.Barrier(2)

        def run(package):
            gate.wait(timeout=5)
            try:
                self.apply(package)
                return "ok"
            except SafetyError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, packages))
        self.assertCountEqual(results, ["ok", "configuration_artifact_quota"])
        self.assertLessEqual(size(self.cache), CACHE_LIMIT)

    def test_processes_compete_for_one_shared_budget(self):
        packages = [self.fixture.package, self.second_package()]
        self.fill(CACHE_LIMIT - max(self.measure(package) for package in packages))
        context = multiprocessing.get_context("spawn")
        gate, results = context.Barrier(2), context.Queue()
        processes = [context.Process(target=install_worker,
            args=(self.state, self.fixture.profile, package.SerializeToString(), gate, results))
            for package in packages]
        try:
            for process in processes:
                process.start()
            output = [results.get(timeout=15) for _ in processes]
            for process in processes:
                process.join(5)
                self.assertEqual(process.exitcode, 0)
            self.assertEqual(sum(row[0] == "ok" for row in output), 1)
            self.assertIn(("error", "configuration_artifact_quota"), output)
            self.assertLessEqual(size(self.cache), CACHE_LIMIT)
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(5)
            results.close()
            results.join_thread()

    def test_write_failure_retries_without_overwriting_completed_files(self):
        import os
        self.fill(CACHE_LIMIT - self.measure())
        original_replace = os.replace
        calls = []

        def fail_second(source, destination):
            self.assertLessEqual(size(self.cache), CACHE_LIMIT)
            calls.append(destination)
            if len(calls) == 2:
                raise OSError("synthetic interrupted rename")
            original_replace(source, destination)

        with patch("parkvision_agent.artifact_cache.os.replace", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "synthetic interrupted rename"):
                self.apply()
        before = self.snapshot()
        self.assertTrue(before)
        self.assertEqual(list((self.cache / ".staging").iterdir()), [])
        self.apply()
        for path, state in before.items():
            self.assertEqual(self.snapshot()[path], state)
        self.assertEqual(size(self.cache), CACHE_LIMIT)

    def test_process_death_reclaims_only_staging_and_keeps_active_package(self):
        active = self.apply()
        before = self.snapshot()
        package = self.second_package()
        needed = self.measure(package)
        self.fill(CACHE_LIMIT - size(self.cache) - needed)
        context = multiprocessing.get_context("spawn")
        ready, hold = context.Queue(), context.Event()
        process = context.Process(target=interrupted_worker,
            args=(self.state, self.fixture.profile, package.SerializeToString(), ready, hold))
        try:
            process.start()
            temporary, occupied = ready.get(timeout=15)
            self.assertLessEqual(occupied, CACHE_LIMIT)
            process.terminate()
            process.join(5)
            self.assertFalse(process.is_alive())
            self.assertTrue(Path(temporary).is_file())
            installed = self.apply(package)
            self.assertNotEqual(installed.manifest, active.manifest)
            self.assertFalse(Path(temporary).exists())
            self.assertEqual(size(self.cache), CACHE_LIMIT)
            for path, state in before.items():
                self.assertEqual(self.snapshot()[path], state)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
            ready.close()
            ready.join_thread()

    def test_oversized_legacy_cache_never_deletes_active_package(self):
        self.apply()
        before = self.snapshot()
        self.fill(CACHE_LIMIT - size(self.cache) + 1)
        with self.assertRaisesRegex(SafetyError, "configuration_artifact_quota"):
            self.apply()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(size(self.cache), CACHE_LIMIT + 1)
