import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run
from src import distribution, replay


class DistributionTests(unittest.TestCase):
    def test_startup_uses_existing_data_or_offline_seed(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "用户数据" / distribution.WORKBOOK_NAME
            seed = Path(temp) / distribution.WORKBOOK_NAME
            seed.write_bytes(b"classroom workbook")
            with patch.object(distribution, "download", side_effect=AssertionError("应离线启动")):
                self.assertEqual(distribution.resolve_workbook(target, offline=True), distribution.TEMPLATE)
                self.assertFalse(target.exists())
                self.assertEqual(distribution.resolve_workbook(target, seed=seed),target)
                self.assertEqual(target.read_bytes(),seed.read_bytes())
                target.write_bytes(b"existing data")
                self.assertEqual(distribution.resolve_workbook(target, seed=seed),target)
                self.assertEqual(target.read_bytes(),b"existing data")

    def test_unavailable_sample_falls_back_without_poisoning_future_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / distribution.WORKBOOK_NAME
            with patch.object(distribution, "download", side_effect=OSError("offline")):
                self.assertEqual(distribution.resolve_workbook(target, progress=lambda message: None),distribution.TEMPLATE)
            self.assertFalse(target.exists())
        bar = next(b for b in run.historical()[0] if b["date"] == replay.SAMPLE)
        frames = replay.frames(bar, [])
        self.assertTrue(any(f[1]=="print" for f in frames))
        self.assertFalse(run.uses_sample({"day": replay.SAMPLE,"realSample":False}))
        self.assertTrue(run.uses_sample({"day": replay.SAMPLE}))
