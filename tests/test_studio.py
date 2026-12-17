"""Offline tests. No weights, private footage or GPU required."""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "Studio"))
import localenv
from mediaio import Clip
from project_store import Project, recover
from role_store import Library
from shots import boundaries
from identity import search


class StudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=localenv.TEMP)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.c = Clip(
            str(self.root / "example.mp4"),
            640,
            360,
            "24",
            80,
            40,
            mode=1,
            anchor=15,
            hints=[[2, 0.1, 0.1, 0.7, 0.9], [1, 0.3, 0.4]],
            thumb=b"preview",
        )

    def test_shot_boundaries(self):
        features = np.zeros((96, 5))
        features[:, 3:] = [96, 24]
        features[[32, 64], :3] = [75, 72, 0.9]
        self.assertEqual(boundaries(features, 24), [0, 32, 64, 96])

    def test_project_roundtrip(self):
        meta = dict(index=0, pos=15, folder=str(self.root), bg=1, level=1, auto=True, margin=1)
        p = Project(self.root / "shots.matte")
        try:
            p.save([self.c], meta, True)
            self.assertEqual(p.read(), ([self.c], meta))
        finally:
            p.close()

    def test_offline_output_is_preserved(self):
        self.c.result = str(self.root / "moved.mov")
        self.c.status = "完成"
        recover([self.c])
        self.assertTrue(self.c.result)
        self.assertFalse(self.c.available)

    def test_character_library(self):
        db = Library(self.root)
        key = db.name("Demo", "角色")
        im = np.full((64, 48, 3), 120, dtype=np.uint8)
        first = db.add(key, im, "front")
        self.assertIsNone(db.add(key, im, "duplicate"))
        db.add(key, 255 - im, "profile")
        db.active(first, False)
        refs = Library(self.root).selection(key)["refs"]
        self.assertEqual([p["num"] for p in refs], [2])

    def test_multi_reference_matching(self):
        vectors = np.eye(3, dtype="f")
        data = dict(
            head=vectors,
            body=vectors,
            color=vectors,
            boxes=np.array(
                [[i, 0.2, 0.1, 0.5, 0.4, 0.1, 0.1, 0.6, 0.9, 0.9, 0.9] for i in (2, 41, 65)]
            ),
            frames=np.array([2, 41, 65]),
            offset=np.arange(4),
            jpeg=np.arange(3, dtype="u1"),
        )
        refs = [((x, x, x), True) for x in vectors[:2]]
        other = Clip(self.c.path, 640, 360, "24", 80, 80, start=40)
        with (
            patch("identity.index", return_value=data),
            patch.object(Library, "features", return_value=refs),
        ):
            result = search(
                [(0, self.c), (1, other)], None, lambda: None, lambda *_: None, dict(folder=self.root)
            )
        self.assertEqual({r["anchor"] for r in result}, {2, 41})
        self.assertEqual({r["refnum"] for r in result}, {0, 1})


if __name__ == "__main__":
    unittest.main()
