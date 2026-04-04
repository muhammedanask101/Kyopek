from __future__ import annotations

import unittest
from pathlib import Path
import shutil
import uuid

from simlab.codex_mocks import CodexLLMService, CodexMetaProvider, SessionInterfaceStore


class _Parser:
    def parse_incoming(self, payload):
        return payload


class SimLabCodexMocksTests(unittest.TestCase):
    def _session_dir(self) -> Path:
        path = Path("simlab") / "tmp_test_sessions" / uuid.uuid4().hex
        path.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(path, ignore_errors=True))
        return path

    def test_codex_llm_logs_openai_style_requests_and_responses(self) -> None:
        store = SessionInterfaceStore(
            session_dir=self._session_dir(),
            customer_phone="whatsapp:+911",
            provider_phone="whatsapp:+922",
            business_phone="whatsapp:+933",
        )
        service = CodexLLMService(interface_store=store)
        content = service.call_llm([{"role": "system", "content": "Write a WhatsApp-ready message"}, {"role": "user", "content": "{}"}], json_mode=False, tier="balanced")
        planner = service.call_agent_llm([{"role": "user", "content": "{}"}], tier="balanced")
        self.assertTrue(content)
        self.assertIn("action", planner)
        self.assertTrue(store.openai_chat_log_path.exists())
        self.assertTrue(store.openai_planner_log_path.exists())

    def test_codex_meta_provider_logs_customer_and_provider_channels(self) -> None:
        store = SessionInterfaceStore(
            session_dir=self._session_dir(),
            customer_phone="whatsapp:+911",
            provider_phone="whatsapp:+922",
            business_phone="whatsapp:+933",
        )
        provider = CodexMetaProvider(
            parser=_Parser(),
            interface_store=store,
            customer_phone="whatsapp:+911",
            provider_phone="whatsapp:+922",
        )
        provider.send_text("whatsapp:+911", "hello customer", "whatsapp:+933")
        provider.send_text("whatsapp:+922", "hello provider", "whatsapp:+933")
        self.assertIn("hello customer", store.customer_log_path.read_text(encoding="utf-8"))
        self.assertIn("hello provider", store.provider_whatsapp_log_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
