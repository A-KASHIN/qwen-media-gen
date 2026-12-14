"""Project-local output contract: out_root required, layout, resolution order."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qwen_media_gen import config, montage, videos  # noqa: E402
from qwen_media_gen.mcp_server import TOOLS, WRITING_TOOLS, dispatch  # noqa: E402


class TestLayout(unittest.TestCase):
    def test_montage_lives_under_videos(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(config.out_dir("montage", td), Path(td) / "videos" / "montage")
            self.assertEqual(config.out_dir("images", td), Path(td) / "images")
            self.assertEqual(config.out_dir("videos", td), Path(td) / "videos")

    def test_per_kind_env_wins_over_root(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as other:
            with mock.patch.dict(os.environ, {"QWEN_MEDIA_GEN_VIDEOS_DIR": other}):
                self.assertEqual(config.out_dir("videos", td), Path(other).resolve())

    def test_home_env_used_without_root(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"QWEN_MEDIA_GEN_HOME": td}):
                self.assertEqual(config.out_dir("videos"), Path(td).resolve() / "videos")


class TestContract(unittest.TestCase):
    def test_writing_tools_require_out_root_in_schema(self):
        for tool in TOOLS:
            if tool["name"] in WRITING_TOOLS:
                self.assertIn("out_root", tool["inputSchema"]["required"], tool["name"])
                self.assertIn("out_root", tool["inputSchema"]["properties"], tool["name"])

    def test_dispatch_rejects_missing_out_root(self):
        with self.assertRaises(ValueError) as ctx:
            dispatch("extract_frame", {"path": "whatever.mp4"})
        self.assertIn("out_root", str(ctx.exception))

    def test_readonly_tools_need_no_out_root(self):
        with self.assertRaises(Exception) as ctx:
            dispatch("probe_media", {})
        self.assertNotIn("out_root is required", str(ctx.exception))

    def test_collect_writes_under_root_videos(self):
        with tempfile.TemporaryDirectory() as td:
            seen = {}

            def fake_save(url, dest):
                seen["dest"] = Path(dest)
                return {"file": str(dest), "bytes": 1}

            with mock.patch.object(videos, "status", return_value={
                    "task_status": "SUCCEEDED", "video_url": "https://x/v.mp4", "usage": {}}), \
                    mock.patch.object(videos, "save_video", side_effect=fake_save):
                videos.collect("tid", out_name="clip", out_root=td)
            self.assertEqual(seen["dest"], Path(td) / "videos" / "clip.mp4")


class TestLivePaths(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "ffmpeg missing")
    def test_extract_frame_lands_in_root_montage(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.mp4"
            subprocess.run([__import__("shutil").which("ffmpeg"), "-y", "-f", "lavfi",
                            "-i", "testsrc=size=320x240:rate=24", "-t", "1",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                           capture_output=True, check=True)
            out = Path(td) / "project"
            r = montage.extract_frame(str(src), out_root=str(out))
            self.assertTrue(r["single"].startswith(str(out / "videos" / "montage")))
            self.assertTrue(Path(r["single"]).exists())


if __name__ == "__main__":
    unittest.main()
