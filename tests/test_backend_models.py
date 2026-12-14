import os
import sys
import unittest
from pathlib import Path

from pydantic import ValidationError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")

from app.models import CameraCreate, CameraUpdate  # noqa: E402


class CameraModelTests(unittest.TestCase):
    def test_camera_create_accepts_minimal_payload(self):
        camera = CameraCreate(name="North road")
        self.assertEqual(camera.model_dump(), {
            "name": "North road",
            "location": None,
            "source_url": None,
        })

    def test_camera_create_accepts_optional_fields(self):
        camera = CameraCreate(
            name="North road",
            location="Downtown",
            source_url="0",
        )
        self.assertEqual(camera.source_url, "0")
        self.assertEqual(camera.location, "Downtown")

    def test_camera_create_rejects_empty_name(self):
        with self.assertRaises(ValidationError):
            CameraCreate(name="")

    def test_camera_create_rejects_name_over_limit(self):
        with self.assertRaises(ValidationError):
            CameraCreate(name="x" * 101)

    def test_camera_update_distinguishes_omitted_from_null_fields(self):
        update = CameraUpdate(source_url=None)
        self.assertEqual(update.model_dump(exclude_unset=True), {"source_url": None})
        self.assertEqual(CameraUpdate().model_dump(exclude_unset=True), {})

    def test_camera_update_rejects_invalid_status(self):
        with self.assertRaises(ValidationError):
            CameraUpdate(status="broken")


if __name__ == "__main__":
    unittest.main()
