"""Tests for the video tool APIs: share links, evidence packs, reels, audio, enhance.

These render real clips, so they make two short recording segments with
ffmpeg first.
"""

import hashlib
import io
import os
import shutil
import subprocess as sp
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from frigate.models import (
    Event,
    EventNote,
    Export,
    Recordings,
    ReviewSegment,
    ShareLink,
)
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.video_tools import share

FFMPEG = shutil.which("ffmpeg")
SEGMENT_START = 1_700_000_000.0


def make_segment(path: str, seconds: int = 10) -> None:
    sp.run(
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=320x240:rate=10:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:v",
            "libx264",
            "-g",
            "10",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            path,
        ],
        check=True,
        capture_output=True,
    )


@unittest.skipIf(FFMPEG is None, "ffmpeg is not installed")
class TestHttpVideoTools(BaseTestHttp):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media = tempfile.mkdtemp()
        cls.segments = []

        for i in range(2):
            path = os.path.join(cls.media, f"seg{i}.mp4")
            make_segment(path)
            cls.segments.append(path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp([Event, EventNote, Export, Recordings, ReviewSegment, ShareLink])
        # use the system ffmpeg: <path>/bin/ffmpeg
        self.minimal_config["ffmpeg"] = {
            "path": os.path.dirname(os.path.dirname(FFMPEG))
        }
        self.minimal_config["cameras"]["back_yard"] = {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.2:554/video", "roles": ["detect"]}]
            },
            "detect": {"height": 1080, "width": 1920, "fps": 5},
        }
        self.app = self.create_app()
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work, True)

        for target, value in (
            ("frigate.video_tools.share.SHARE_DIR", os.path.join(self.work, "share")),
            ("frigate.video_tools.highlights.EXPORT_DIR", self.work),
            ("frigate.video_tools.highlights.CLIPS_DIR", self.work),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        for camera in ("front_door", "back_yard"):
            for i, path in enumerate(self.segments):
                start = SEGMENT_START + i * 10
                Recordings.insert(
                    id=f"{camera}-{i}",
                    path=path if camera == "front_door" else f"{path}#{camera}",
                    camera=camera,
                    start_time=start,
                    end_time=start + 10,
                    duration=10,
                    motion=1,
                    objects=0,
                    dBFS=-20 if i == 0 else -60,
                    segment_size=0.1,
                ).execute()

        # back_yard rows point at the same files through a fragment, which
        # ffmpeg can't open; give them real copies instead
        for i, path in enumerate(self.segments):
            copy = os.path.join(self.work, f"back{i}.mp4")
            shutil.copy(path, copy)
            Recordings.update(path=copy).where(
                Recordings.id == f"back_yard-{i}"
            ).execute()

    # enhance

    def test_enhanced_frame(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/enhanced.jpg",
                params={"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5, "scale": 2},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertTrue(response.content.startswith(b"\xff\xd8"))

    def test_enhanced_frame_with_stack(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/enhanced.jpg",
                params={"stack": 4, "denoise": False},
            )

        self.assertEqual(response.status_code, 200)

    def test_enhanced_frame_reports_frames_and_ai(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/enhanced.jpg",
                params={
                    "x": 0.3,
                    "y": 0.3,
                    "w": 0.3,
                    "h": 0.3,
                    "stack": 5,
                    "ai": True,
                    "straighten": True,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-frames-total"], "5")
        self.assertGreaterEqual(int(response.headers["x-frames-used"]), 1)
        self.assertEqual(response.headers["x-enhance-ai"], "true")

    def test_read_text_needs_lpr(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/read_text"
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["reason"], "lpr_disabled")

    def test_read_text_votes_on_reads(self):
        self.minimal_config["lpr"] = {"enabled": True}
        app = self.create_app()
        reads = [("ABC123", 0.9), ("ABC123", 0.8), ("A8C123", 0.7)]

        with (
            patch(
                "frigate.api.video_tools.request_reads", return_value=reads
            ) as requested,
            AuthTestClient(app) as client,
        ):
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/read_text",
                params={"stack": 3, "ai": True},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["candidates"][0]["text"], "ABC123")
        self.assertEqual(body["frames_with_text"], 3)
        # the combined picture plus each lined up frame
        self.assertEqual(len(requested.call_args.args[2]), body["frames_read"])

    def test_read_text_names_known_plates(self):
        self.minimal_config["lpr"] = {
            "enabled": True,
            "known_plates": {"Captiva": ["BMI94M"]},
        }
        app = self.create_app()
        reads = [("BM1-94M", 0.8), ("8M194M", 0.7), ("BM194M", 0.75)]

        with (
            patch("frigate.api.video_tools.request_reads", return_value=reads),
            AuthTestClient(app) as client,
        ):
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/read_text"
            )

        self.assertEqual(response.status_code, 200)
        best = response.json()["candidates"][0]
        self.assertEqual(best["text"], "BM194M")
        self.assertEqual(best["known_name"], "Captiva")

    def test_read_text_when_reader_is_busy(self):
        self.minimal_config["lpr"] = {"enabled": True}
        app = self.create_app()

        with (
            patch("frigate.api.video_tools.request_reads", return_value=None),
            AuthTestClient(app) as client,
        ):
            response = client.get(
                f"/front_door/recordings/{SEGMENT_START + 3}/read_text"
            )

        self.assertEqual(response.status_code, 503)

    def test_enhanced_frame_without_recording(self):
        with AuthTestClient(self.app) as client:
            response = client.get("/front_door/recordings/5.0/enhanced.jpg")

        self.assertEqual(response.status_code, 404)

    # evidence packs

    def _read_pack(self, content: bytes) -> zipfile.ZipFile:
        archive = zipfile.ZipFile(io.BytesIO(content))

        # every line of SHA256SUMS must match the file it names
        for line in archive.read("SHA256SUMS").decode().splitlines():
            digest, name = line.split("  ", 1)
            self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)

        return archive

    def test_review_evidence_pack(self):
        self.insert_mock_event("1.0-obj", start_time=SEGMENT_START + 2)
        EventNote.insert(
            event_id="1.0-obj",
            camera="front_door",
            notes="Parcel taken",
            tags=["theft"],
            updated_at=time.time(),
        ).execute()
        self.insert_mock_review_segment(
            "rev1",
            start_time=SEGMENT_START + 4,
            end_time=SEGMENT_START + 12,
            data={"detections": ["1.0-obj"], "objects": ["person"]},
        )

        with AuthTestClient(self.app) as client:
            response = client.get(
                "/review/rev1/evidence.zip",
                params={"include_other_cameras": True, "padding": 2},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/zip")
        archive = self._read_pack(response.content)
        names = set(archive.namelist())
        self.assertIn("clips/front_door.mp4", names)
        self.assertIn("clips/back_yard.mp4", names)
        self.assertIn("README.txt", names)

        import json

        incident = json.loads(archive.read("incident.json"))
        self.assertEqual(incident["review"]["id"], "rev1")
        self.assertEqual(incident["objects"][0]["notes"], "Parcel taken")
        self.assertEqual(incident["objects"][0]["tags"], ["theft"])
        self.assertEqual(incident["start_time"], SEGMENT_START + 2)

    def test_review_evidence_pack_before_and_after(self):
        self.insert_mock_review_segment(
            "rev-ba", start_time=SEGMENT_START + 4, end_time=SEGMENT_START + 8
        )

        with AuthTestClient(self.app) as client:
            response = client.get(
                "/review/rev-ba/evidence.zip", params={"before": 3, "after": 7}
            )

        self.assertEqual(response.status_code, 200)
        import json

        incident = json.loads(self._read_pack(response.content).read("incident.json"))
        self.assertEqual(incident["start_time"], SEGMENT_START + 1)
        self.assertEqual(incident["end_time"], SEGMENT_START + 15)

    def test_range_evidence_pack_limits(self):
        with AuthTestClient(self.app) as client:
            too_long = client.get(
                f"/front_door/start/{SEGMENT_START}/end/{SEGMENT_START + 7200}/evidence.zip"
            )
            empty = client.get("/front_door/start/10/end/20/evidence.zip")
            ok = client.get(
                f"/front_door/start/{SEGMENT_START + 1}/end/{SEGMENT_START + 15}/evidence.zip",
                params={"cameras": "back_yard,not_a_camera"},
            )

        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(empty.status_code, 404)
        self.assertEqual(ok.status_code, 200)
        names = self._read_pack(ok.content).namelist()
        self.assertIn("clips/back_yard.mp4", names)
        self.assertNotIn("clips/not_a_camera.mp4", names)

    def test_review_evidence_pack_respects_camera_access(self):
        self.insert_mock_review_segment("rev2", start_time=SEGMENT_START)

        from frigate.api.auth import get_allowed_cameras_for_filter

        async def only_back_yard():
            return ["back_yard"]

        self.app.dependency_overrides[get_allowed_cameras_for_filter] = only_back_yard

        with AuthTestClient(self.app) as client:
            response = client.get("/review/rev2/evidence.zip")

        self.assertEqual(response.status_code, 403)

    # audio

    def test_audio_review(self):
        self.insert_mock_review_segment(
            "rev-audio",
            start_time=SEGMENT_START + 1,
            data={"audio": ["bark"], "objects": []},
        )
        self.insert_mock_review_segment(
            "rev-quiet", start_time=SEGMENT_START + 2, data={"objects": ["person"]}
        )

        with AuthTestClient(self.app) as client:
            response = client.get(
                "/front_door/audio/review",
                params={
                    "after": SEGMENT_START,
                    "before": SEGMENT_START + 60,
                    "bucket": 10,
                    "threshold": -30,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body["timeline"],
            [
                {"time": SEGMENT_START, "dBFS": -20},
                {"time": SEGMENT_START + 10, "dBFS": -60},
            ],
        )
        self.assertEqual(len(body["loud"]), 1)
        self.assertEqual(body["loud"][0]["peak"], -20)
        self.assertEqual([s["id"] for s in body["sounds"]], ["rev-audio"])
        self.assertEqual(body["sounds"][0]["labels"], ["bark"])

    def test_audio_clip(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                f"/front_door/start/{SEGMENT_START + 2}/end/{SEGMENT_START + 14}/audio.m4a"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/mp4")
        self.assertGreater(len(response.content), 1000)

    # highlight reels

    def test_highlight_reel_becomes_an_export(self):
        local = time.localtime(SEGMENT_START)
        day = time.strftime("%Y-%m-%d", local)
        self.insert_mock_review_segment(
            "a1", start_time=SEGMENT_START + 2, end_time=SEGMENT_START + 6
        )
        self.insert_mock_review_segment(
            "a2", start_time=SEGMENT_START + 12, end_time=SEGMENT_START + 18
        )

        started = []

        class InlineThread:
            def __init__(self, target, name, daemon):
                self.target = target

            def start(self):
                started.append(True)
                self.target()

        with patch("frigate.api.video_tools.threading.Thread", InlineThread):
            with AuthTestClient(self.app) as client:
                response = client.post(
                    "/front_door/highlights", json={"date": day, "seconds_per_item": 3}
                )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(started, [True])
        export = Export.get()
        self.assertFalse(export.in_progress)
        self.assertTrue(export.name.startswith("Highlights front door"))
        self.assertTrue(os.path.getsize(export.video_path) > 1000)

    def test_highlight_reel_without_items(self):
        with AuthTestClient(self.app) as client:
            response = client.post(
                "/front_door/highlights", json={"date": "2020-01-01"}
            )

        self.assertEqual(response.status_code, 404)

    # share links

    def test_share_link_round_trip(self):
        with patch("frigate.api.video_tools.render_in_background"):
            with AuthTestClient(self.app) as client:
                created = client.post(
                    "/front_door/share",
                    json={
                        "start_time": SEGMENT_START + 2,
                        "end_time": SEGMENT_START + 12,
                        "expires_hours": 2,
                        "title": "Fox <b>on the lawn</b>",
                    },
                )

        self.assertEqual(created.status_code, 200)
        link = created.json()
        self.assertEqual(link["created_by"], "admin")
        self.assertEqual(link["path"], f"api/share/{link['id']}")

        # the public routes need no identity headers at all
        with TestClient(self.app) as public:
            page = public.get(f"/share/{link['id']}")
            video = public.get(f"/share/{link['id']}/video.mp4")

        self.assertEqual(page.status_code, 200)
        self.assertIn("Fox &lt;b&gt;on the lawn&lt;/b&gt;", page.text)
        self.assertIn(f"{link['id']}/video.mp4", page.text)
        self.assertEqual(video.status_code, 200)
        self.assertEqual(video.headers["content-type"], "video/mp4")
        self.assertEqual(ShareLink.get().views, 1)

    def test_share_link_public_with_admin_enforced(self):
        app = self.create_app(enforce_default_admin=True)
        link = ShareLink.create(
            id=share.new_token(),
            camera="front_door",
            start_time=SEGMENT_START,
            end_time=SEGMENT_START + 5,
            created_at=time.time(),
            expires_at=time.time() + 60,
        )

        with TestClient(app) as public:
            page = public.get(
                f"/share/{link.id}",
                headers={"remote-user": "x", "remote-role": "viewer"},
            )
            listing = public.get(
                "/share_links", headers={"remote-user": "x", "remote-role": "viewer"}
            )

        self.assertEqual(page.status_code, 200)
        self.assertEqual(listing.status_code, 403)

    def test_expired_and_unknown_links(self):
        link = ShareLink.create(
            id=share.new_token(),
            camera="front_door",
            start_time=SEGMENT_START,
            end_time=SEGMENT_START + 5,
            created_at=time.time() - 100,
            expires_at=time.time() - 1,
        )

        with TestClient(self.app) as public:
            self.assertEqual(public.get(f"/share/{link.id}").status_code, 404)
            self.assertEqual(public.get(f"/share/{link.id}/video.mp4").status_code, 404)
            self.assertEqual(public.get("/share/nope").status_code, 404)

        self.assertEqual(share.cleanup_expired(), 1)
        self.assertEqual(ShareLink.select().count(), 0)

    def test_share_link_limits(self):
        with patch("frigate.api.video_tools.render_in_background"):
            with AuthTestClient(self.app) as client:
                too_long = client.post(
                    "/front_door/share",
                    json={"start_time": 0, "end_time": 3600},
                )
                too_late = client.post(
                    "/front_door/share",
                    json={"start_time": 0, "end_time": 10, "expires_hours": 1000},
                )
                backwards = client.post(
                    "/front_door/share",
                    json={"start_time": 10, "end_time": 0},
                )

        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(too_late.status_code, 400)
        self.assertEqual(backwards.status_code, 400)

    def test_list_and_revoke(self):
        with patch("frigate.api.video_tools.render_in_background"):
            with AuthTestClient(self.app) as client:
                link = client.post(
                    "/front_door/share",
                    json={"start_time": SEGMENT_START, "end_time": SEGMENT_START + 5},
                ).json()
                listed = client.get("/share_links").json()
                revoked = client.delete(f"/share_links/{link['id']}")
                missing = client.delete(f"/share_links/{link['id']}")

        self.assertEqual([entry["id"] for entry in listed], [link["id"]])
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(missing.status_code, 404)

    def test_share_routes_are_not_read_as_cameras(self):
        # /{camera_name}/{label}/clip.mp4 style routes must not catch /share/...
        with TestClient(self.app) as public:
            response = public.get(f"/share/{'a' * 32}/video.mp4")

        self.assertEqual(response.status_code, 404)
        self.assertIn("expired", response.json()["message"])


if __name__ == "__main__":
    unittest.main()
