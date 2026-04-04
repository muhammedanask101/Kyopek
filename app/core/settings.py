from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path


def load_env_file() -> None:
    env_path = Path(".env")
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class Settings:
    def __init__(self) -> None:
        load_env_file()
        self.environment = os.getenv("ENV", "dev").strip().lower() or "dev"
        self.debug_mode = os.getenv("DEBUG_MODE", os.getenv("DEBUG", "")).strip().lower() in {"1", "true", "yes", "on"}
        self.mongodb_uri = os.getenv("MONGODB_URI", "").strip()
        self.mongodb_db_name = os.getenv("MONGODB_DB_NAME", "").strip() or "whatsapp_agent"
        self.session_secret = os.getenv("MANAGER_SESSION_SECRET", "").strip() or secrets.token_urlsafe(48)
        self.session_https_only = self.environment in {"prod", "production"}
        self.session_same_site = os.getenv("SESSION_SAME_SITE", "lax").strip().lower() or "lax"
        self.session_cookie_domain = os.getenv("SESSION_COOKIE_DOMAIN", "").strip() or None
        self.openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_api_url = os.getenv("OPENAI_API_URL", "https://api.openai.com/v1/chat/completions").strip()
        self.openai_audio_api_url = os.getenv("OPENAI_AUDIO_API_URL", "https://api.openai.com/v1/audio/transcriptions").strip()
        self.openai_models = {
            "cheap": os.getenv("OPENAI_CHEAP_MODEL", os.getenv("OPENAI_MODEL", "gpt-4.1-mini")).strip(),
            "balanced": os.getenv("OPENAI_BALANCED_MODEL", os.getenv("OPENAI_MODEL", "gpt-4.1-mini")).strip(),
            "strong": os.getenv("OPENAI_STRONG_MODEL", os.getenv("OPENAI_SMART_MODEL", os.getenv("OPENAI_MODEL", "gpt-4.1"))).strip(),
        }
        self.openai_audio_model = os.getenv("OPENAI_AUDIO_MODEL", "gpt-4o-mini-transcribe").strip()
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_api_url = os.getenv("GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta/models").strip()
        self.gemini_models = {
            "cheap": os.getenv("GEMINI_CHEAP_MODEL", "gemini-2.0-flash").strip(),
            "balanced": os.getenv("GEMINI_BALANCED_MODEL", "gemini-2.0-flash").strip(),
            "strong": os.getenv("GEMINI_STRONG_MODEL", "gemini-2.5-pro").strip(),
        }
        provider_priority = os.getenv("LLM_PROVIDER_PRIORITY", "openai,gemini").strip()
        self.llm_provider_priority = [item.strip().lower() for item in provider_priority.split(",") if item.strip()]
        self.meta_graph_api_version = os.getenv("META_GRAPH_API_VERSION", "v19.0").strip() or "v19.0"
        self.meta_graph_api_base_url = os.getenv("META_GRAPH_API_BASE_URL", "https://graph.facebook.com").strip().rstrip("/")
        self.meta_whatsapp_access_token = os.getenv("META_WHATSAPP_ACCESS_TOKEN", "").strip()
        self.meta_whatsapp_phone_number_id = os.getenv("META_WHATSAPP_PHONE_NUMBER_ID", "").strip()
        self.meta_whatsapp_verify_token = os.getenv("META_WHATSAPP_VERIFY_TOKEN", "").strip()
        self.meta_app_secret = os.getenv("META_APP_SECRET", "").strip()
        self.messaging_rate_limit_per_minute = int(float(os.getenv("MESSAGING_RATE_LIMIT_PER_MINUTE", "30")))
        self.messaging_retry_max_attempts = int(float(os.getenv("MESSAGING_RETRY_MAX_ATTEMPTS", "4")))
        self.manager_email = os.getenv("MANAGER_EMAIL", "").strip().lower()
        self.manager_password = os.getenv("MANAGER_PASSWORD", "").strip()
        self.automation_interval_seconds = int(float(os.getenv("AUTOMATION_INTERVAL_SECONDS", "120")))
        self.public_contract_base_url = os.getenv("PUBLIC_CONTRACT_BASE_URL", "http://localhost:3000").strip().rstrip("/")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
