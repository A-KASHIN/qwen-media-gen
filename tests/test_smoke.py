"""Offline tests: validation logic and wiring, no network, no Credits."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qwen_media_gen import montage, videos  # noqa: E402
from qwen_media_gen.mcp_server import TOOLS, dispatch  # noqa: E402


class TestSchemas(unittest.TestCase):
    def test_tools_are_valid_json_schemas(self):
        names = [t["name"] for t in TOOLS]
        self.assertEqual(len(names), len(set(names)), "duplicate tool names")
        for tool in TOOLS:
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object", tool["name"])
            for prop in schema.get("properties", {}).values():
                self.assertIn("type", prop, tool["name"])

    def test_dispatch_covers_every_tool(self):
        for tool in TOOLS:
            if tool["name"] in ("list_video_models", "list_media_dirs"):
                continue
            with self.assertRaises(Exception):
                dispatch(tool["name"], {})  # missing args must raise, not silently pass


class TestValidation(unittest.TestCase):
    def test_unknown_model(self):
        with self.assertRaises(ValueError):
            videos.build_request("nope", {"prompt": "x"})

    def test_happyhorse_rejects_ratio_out_of_range(self):
        with self.assertRaises(ValueError):
            videos.build_request("happyhorse-1.1-t2v", {"prompt": "x", "ratio": "adaptive"})

    def test_happyhorse_duration_window(self):
        with self.assertRaises(ValueError):
            videos.build_request("happyhorse-1.1-t2v", {"prompt": "x", "duration": 20})
        body = videos.build_request("happyhorse-1.1-t2v", {"prompt": "x", "duration": 15})
        self.assertEqual(body["parameters"]["duration"], 15)

    def test_wan3_duration_window(self):
        with self.assertRaises(ValueError):
            videos.build_request("wan3.0-video", {"prompt": "x", "duration": 40})

    def test_happywan_allows_45s_and_smart(self):
        for dur in (-1, 45):
            body = videos.build_request("happywan", {"prompt": "x", "duration": dur})
            self.assertEqual(body["parameters"]["duration"], dur)

    def test_edit_requires_reference_video(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {"prompt": "x", "task_type": "edit"})

    def test_edit_forces_smart_duration(self):
        body = videos.build_request("happywan", {
            "prompt": "x", "task_type": "edit", "duration": 10,
            "media": [{"type": "reference_video", "url": "https://e/v.mp4"}],
        })
        self.assertEqual(body["parameters"]["duration"], -1)

    def test_edit_rejects_non_adaptive_ratio(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {
                "prompt": "x", "task_type": "edit", "ratio": "16:9",
                "media": [{"type": "reference_video", "url": "https://e/v.mp4"}],
            })

    def test_extend_without_video_is_rejected(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {"prompt": "x", "task_type": "extend"})

    def test_extend_rejects_extra_media(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {
                "prompt": "x", "task_type": "extend",
                "media": [{"type": "reference_video", "url": "https://e/v.mp4"},
                          {"type": "reference_image", "url": "https://e/i.jpg"}],
            })

    def test_frames_and_references_cannot_mix(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {
                "prompt": "x",
                "media": [{"type": "first_frame", "url": "https://e/a.jpg"},
                          {"type": "reference_image", "url": "https://e/b.jpg"}],
            })

    def test_prompt_length_guard(self):
        with self.assertRaises(ValueError):
            videos.build_request("wan3.0-video", {"prompt": "x" * 20001})

    def test_no_prompt_and_no_media(self):
        with self.assertRaises(ValueError):
            videos.build_request("happywan", {})

    def test_file_input_forces_prompt_extend(self):
        body = videos.build_request("wan3.0-video", {
            "prompt": "make an ad", "media": [{"type": "file", "url": "https://e/a.pptx"}],
            "prompt_extend": False,
        })
        self.assertTrue(body["parameters"]["prompt_extend"])

    def test_remote_urls_pass_through_untouched(self):
        body = videos.build_request("happywan", {
            "prompt": "x", "task_type": "auto",
            "media": [{"type": "first_frame", "url": "https://example.com/a.png"}],
        })
        self.assertEqual(body["input"]["media"][0]["url"], "https://example.com/a.png")

    def test_local_image_becomes_data_uri(self):
        # a tiny real PNG written to the OS temp dir; no network involved
        import base64, tempfile, os
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")
        fd, path = tempfile.mkstemp(suffix=".png")
        with os.fdopen(fd, "wb") as fh:
            fh.write(png)
        try:
            body = videos.build_request("happywan", {
                "prompt": "x", "media": [{"type": "first_frame", "url": path}],
            })
            self.assertTrue(body["input"]["media"][0]["url"].startswith("data:image/png;base64,"))
        finally:
            os.unlink(path)

    def test_local_video_is_rejected_with_guidance(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".mp4")
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"\x00" * 16)
        try:
            from qwen_media_gen.upload import UnsupportedMedia
            with self.assertRaises(UnsupportedMedia) as ctx:
                videos.build_request("happywan", {
                    "prompt": "x", "task_type": "edit",
                    "media": [{"type": "reference_video", "url": path}],
                })
            self.assertIn("publicly reachable file URL", str(ctx.exception))
        finally:
            os.unlink(path)

    def test_unsupported_image_extension(self):
        import tempfile, os
        from qwen_media_gen.upload import UnsupportedMedia, to_data_uri
        fd, path = tempfile.mkstemp(suffix=".tiff")
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"II*\x00fake")
        try:
            with self.assertRaises(UnsupportedMedia):
                to_data_uri(path, "image")
        finally:
            os.unlink(path)

    def test_task_type_only_for_happywan(self):
        with self.assertRaises(ValueError):
            videos.build_request("wan3.0-video", {"prompt": "x", "task_type": "edit"})

    def test_watermark_defaults_differ_by_family(self):
        hh = videos.build_request("happyhorse-1.1-t2v", {"prompt": "x"})
        hw = videos.build_request("happywan", {"prompt": "x"})
        self.assertTrue(hh["parameters"]["watermark"])
        self.assertFalse(hw["parameters"]["watermark"])


class TestPixelTable(unittest.TestCase):
    def test_aliases_resolve_to_real_limits(self):
        cat = videos.catalog()
        for alias in ("happywan-prime", "happywan-prime-us", "wan3.0-video-prime"):
            self.assertEqual(cat[alias]["resolutions"], ("480P", "720P", "1080P"), alias)
            self.assertNotIn("_alias_of", cat[alias], alias)
        self.assertEqual(cat["happywan-prime"]["duration"], (-1, 2, 45))

    def test_fits_match_documented_geometry(self):
        self.assertEqual(montage.FITS["16:9"]["720P"], (1280, 720))
        self.assertEqual(montage.FITS["9:16"]["1080P"], (1080, 1920))
        for ratio, tiers in montage.FITS.items():
            for tier, (w, h) in tiers.items():
                self.assertGreater(w, 0, f"{ratio} {tier}")
                self.assertLessEqual(max(w, h) / min(w, h), 8.0, f"{ratio} {tier} exceeds 8:1")


if __name__ == "__main__":
    unittest.main()
