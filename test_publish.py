import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

import publish

POST = {
    "approved": True, "type": "post", "pages": ["nazareth"], "networks": ["facebook", "instagram"],
    "images": ["a.jpg"], "caption": "نص",
}


class PublishTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("media", "posts"):
            (self.root / name).mkdir()
        for name in ("a.jpg", "b.jpg"):
            (self.root / "media" / name).write_bytes(b"\xff\xd8\xff0")
        self.calls, self.saves, self.errors = [], [], {}
        env = {"GITHUB_REPOSITORY": "o/r", "MEDIA_SHA": "abc"}
        for patch in (
            mock.patch.object(publish, "ROOT", self.root),
            mock.patch.object(publish, "call", self.fake_call),
            mock.patch.object(publish, "push_state", self.fake_push),
            mock.patch.object(publish.time, "sleep"),
            mock.patch.dict(publish.os.environ, env),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_push(self, message):
        self.saves.append((message, len(self.published())))

    def fake_call(self, method, path, token, **params):
        self.calls.append((method, path, params))
        for part, error in self.errors.items():
            if part in path:
                raise error
        if "access_token" in params.get("fields", ""):
            return {"name": "N", "access_token": "PAGE", "instagram_business_account": {"id": "IG", "username": "u"}}
        if params.get("fields") == "status_code":
            return {"status_code": "FINISHED"}
        return {"id": str(len(self.calls))}

    def published(self):
        return [c for c in self.calls if c[0] == "POST"]

    def go(self, late=timedelta(minutes=1), **changes):
        post = {**POST, "publish_at": (publish.now() - late).isoformat(), **changes}
        (self.root / "posts" / "p.json").write_text(json.dumps(post), "utf-8")
        with redirect_stdout(io.StringIO()):
            return publish.run("KEY")

    def state(self):
        return {k: v["status"] for k, v in json.loads((self.root / "state/p.json").read_text("utf-8")).items()}

    def test_publishes_both_once(self):
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.state(), {"nazareth/facebook": "published", "nazareth/instagram": "published"})
        count = len(self.published())
        self.assertEqual(self.go(), 0)
        self.assertEqual(len(self.published()), count)

    def test_claim_is_saved_before_publishing(self):
        self.go()
        self.assertEqual(self.saves[0], ("p: started", 0))

    def test_nothing_published_when_claim_cannot_be_saved(self):
        with mock.patch.object(publish, "push_state", side_effect=OSError):
            with self.assertRaises(OSError):
                self.go()
        self.assertEqual(self.published(), [])

    def test_unapproved_and_future_wait(self):
        self.go(approved=False)
        self.go(late=timedelta(minutes=-5))
        self.assertEqual(self.calls, [])

    def test_very_late_is_missed(self):
        self.assertEqual(self.go(late=timedelta(hours=7)), 1)
        self.assertEqual(set(self.state().values()), {"missed"})
        self.assertEqual(self.published(), [])

    def test_one_failure_does_not_stop_the_other_or_retry(self):
        self.errors["/photos"] = publish.MetaError("no")
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.state(), {"nazareth/facebook": "failed", "nazareth/instagram": "published"})
        count = len(self.published())
        self.go()
        self.assertEqual(len(self.published()), count)

    def test_unclear_answer_is_checked_by_hand(self):
        self.errors["media_publish"] = publish.Uncertain("timeout")
        self.go()
        self.assertEqual(self.state()["nazareth/instagram"], "check_by_hand")

    def test_story_and_carousel(self):
        self.assertEqual(self.go(type="story", caption=""), 0)
        self.assertTrue(any("photo_stories" in c[1] for c in self.calls))
        self.assertTrue(any(c[2].get("media_type") == "STORIES" for c in self.calls))
        (self.root / "state/p.json").unlink()
        self.assertEqual(self.go(images=["a.jpg", "b.jpg"]), 0)
        self.assertTrue(any(c[2].get("media_type") == "CAROUSEL" for c in self.calls))
        self.assertTrue(any("attached_media" in c[2] for c in self.calls))

    def test_bad_files_are_refused(self):
        (self.root / "media/c.jpg").write_bytes(b"PNG")
        for change in (
            {"approved": "false"}, {"pages": ["shop"]}, {"networks": []}, {"caption": " "},
            {"images": ["../x.jpg"]}, {"images": ["c.jpg"]}, {"publish_at": "2027-01-05T18:00:00"},
            {"pages": ["tamra", "tamra"]}, {"caption": "050-3178567"},
        ):
            with self.subTest(change):
                self.assertEqual(self.go(**change), 1)
        self.assertEqual(self.calls, [])


class CallTest(unittest.TestCase):
    def test_errors_never_show_the_key(self):
        body = io.BytesIO(b'{"error": {"message": "bad", "code": 190}}')
        cases = (
            (urllib.error.HTTPError("u", 400, "x", {}, body), publish.MetaError),
            (urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO(b"")), publish.Uncertain),
            (TimeoutError("SECRET"), publish.Uncertain),
        )
        for raised, expected in cases:
            with mock.patch("urllib.request.urlopen", side_effect=raised) as opened:
                with self.assertRaises(expected) as caught:
                    publish.call("GET", "me", "SECRET", fields="id")
                self.assertNotIn("SECRET", str(caught.exception))
                self.assertNotIn("SECRET", opened.call_args.args[0].full_url)


if __name__ == "__main__":
    unittest.main()
