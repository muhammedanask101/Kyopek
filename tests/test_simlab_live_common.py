from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

from simlab.live_common import load_runtime, make_meta_webhook_payload, save_runtime


class SimLabLiveCommonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session_label = f"test_{uuid.uuid4().hex}"
        self.runtime_dir = Path("simlab") / "live" / self.session_label
        self.addCleanup(lambda: shutil.rmtree(self.runtime_dir, ignore_errors=True))

    def test_runtime_round_trip(self) -> None:
        payload = {"session_label": self.session_label, "app_base_url": "http://127.0.0.1:9000"}
        save_runtime(self.session_label, payload)
        self.assertEqual(load_runtime(self.session_label)["app_base_url"], "http://127.0.0.1:9000")

    def test_make_meta_webhook_payload(self) -> None:
        payload = make_meta_webhook_payload(
            from_phone="whatsapp:+919100000001",
            to_phone="whatsapp:+919300000001",
            text="hello",
            message_id="wamid.1",
        )
        message = payload["entry"][0]["changes"][0]["value"]["messages"][0]
        self.assertEqual(message["from"], "919100000001")
        self.assertEqual(message["text"]["body"], "hello")


if __name__ == "__main__":
    unittest.main()
