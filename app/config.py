"""Configuration. All secrets come from environment variables only."""
from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import __version__


class Settings(BaseSettings):
    # Variables come from the environment (systemd EnvironmentFile / docker env_file). A local .env is read too,
    # for `make run`; PRILAVOK_ENV_FILE="" turns that off (tests must not depend on the machine they run on).
    model_config = SettingsConfigDict(env_file=os.environ.get("PRILAVOK_ENV_FILE", ".env") or None,
                                      env_prefix="", extra="ignore")

    # Runtime
    environment: str = Field(default="development", alias="PRILAVOK_ENV")  # development | production
    log_level: str = Field(default="INFO", alias="PRILAVOK_LOG_LEVEL")
    app_version: str = Field(default=__version__, alias="PRILAVOK_VERSION")
    # Background jobs (price watches, reminders). Exactly one process of a deployment must run them.
    worker_enabled: bool = Field(default=True, alias="PRILAVOK_WORKER")
    voice_url: str = Field(default="http://127.0.0.1:18996", alias="PRILAVOK_VOICE_URL")

    # Base
    db_path: str = Field(default="data/prilavok.db", alias="PRILAVOK_DB_PATH")
    public_base_url: str = Field(default="http://127.0.0.1:18990", alias="PRILAVOK_PUBLIC_URL")
    # Fernet key used to encrypt merchant MCP tokens at rest
    secret_key: str = Field(default="", alias="PRILAVOK_SECRET_KEY")
    # "name:key,name2:key2" — keys for external MCP clients of Prilavok
    client_keys: str = Field(default="", alias="PRILAVOK_CLIENT_KEYS")
    # Admin password for onboarding / admin actions in UI
    admin_token: str = Field(default="", alias="PRILAVOK_ADMIN_TOKEN")
    # Allow connecting shops in clearly-labelled SIMULATOR payment mode
    allow_simulator: bool = Field(default=True, alias="PRILAVOK_ALLOW_SIMULATOR")

    # Buyer sign-in (OAuth 2.1 + PKCE). Unset → the button is not shown. Only the account id, name and avatar are read.
    # VK ID: id.vk.ru → «Веб-сайт», redirect {PRILAVOK_PUBLIC_URL}/auth/vk/callback. Yandex ID: oauth.yandex.ru,
    # Callback URI {PRILAVOK_PUBLIC_URL}/auth/yandex/callback, access «login:info» + «login:avatar».
    vk_client_id: str = Field(default="", alias="VK_ID_CLIENT_ID")
    vk_client_secret: str = Field(default="", alias="VK_ID_CLIENT_SECRET")
    yandex_client_id: str = Field(default="", alias="YANDEX_CLIENT_ID")
    yandex_client_secret: str = Field(default="", alias="YANDEX_CLIENT_SECRET")

    # YooKassa MCP
    yookassa_mcp_url: str = Field(default="https://mcp.yookassa.ru", alias="YOOKASSA_MCP_URL")
    yookassa_api_url: str = Field(default="https://api.yookassa.ru/v3", alias="YOOKASSA_API_URL")
    mcp_timeout_s: float = Field(default=20.0, alias="YOOKASSA_MCP_TIMEOUT")
    # Accept YooKassa HTTP notifications only from YooKassa's published addresses (the body is re-checked anyway)
    webhook_ip_check: bool = Field(default=True, alias="YOOKASSA_WEBHOOK_IP_CHECK")

    # Telegram bot (notifications, shopping in chat, Mini App)
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_bot_name: str = Field(default="counterru_bot", alias="TELEGRAM_BOT_NAME")
    # "support": the bot only takes questions and forwards them to TELEGRAM_SUPPORT_CHATS (reply there → answer to the user).
    # "shop": the old shopping-in-chat mode. Order notifications work in both.
    telegram_mode: str = Field(default="support", alias="TELEGRAM_MODE")
    telegram_support_chats: str = Field(default="579441271,982021218", alias="TELEGRAM_SUPPORT_CHATS")

    # Who owns the site: surname with initials (or the company name) and an e-mail for legal messages. Shown on /recommendations,
    # art. 10.2-2 of the Russian law 149-FZ asks for both on a site with recommendations.
    owner_name: str = Field(default="", alias="PRILAVOK_OWNER_NAME")
    owner_email: str = Field(default="", alias="PRILAVOK_OWNER_EMAIL")

    # LLM (buyer agent)
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-opus-5-5", alias="PRILAVOK_LLM_MODEL")
    anthropic_effort: str = Field(default="medium", alias="PRILAVOK_LLM_EFFORT")
    anthropic_fallbacks: bool = Field(default=True, alias="PRILAVOK_LLM_FALLBACKS")
    agent_max_steps: int = Field(default=12, alias="PRILAVOK_AGENT_MAX_STEPS")
    # "anthropic" | "local" | "" (auto: Anthropic if a key is set, otherwise a local model if it is up)
    llm_provider: str = Field(default="", alias="PRILAVOK_LLM_PROVIDER")
    ollama_url: str = Field(default="http://127.0.0.1:11434", alias="OLLAMA_URL")
    local_model: str = Field(default="", alias="PRILAVOK_LOCAL_MODEL")
    local_num_ctx: int = Field(default=8192, alias="PRILAVOK_LOCAL_NUM_CTX")
    local_history: int = Field(default=16, alias="PRILAVOK_LOCAL_HISTORY")
    local_timeout_s: float = Field(default=180.0, alias="PRILAVOK_LOCAL_TIMEOUT")
    local_think: bool | None = Field(default=False, alias="PRILAVOK_LOCAL_THINK")
    # CPU generates ~10 tokens/s: a short answer is the main speed lever (the cards are on screen anyway)
    local_max_out: int = Field(default=200, alias="PRILAVOK_LOCAL_MAX_OUT")

    # Policy
    max_order_total_rub: int = Field(default=150_000, alias="PRILAVOK_MAX_ORDER_RUB")
    max_qty_per_line: int = Field(default=10, alias="PRILAVOK_MAX_QTY")
    pending_unknown_grace_s: int = Field(default=600, alias="PRILAVOK_UNKNOWN_GRACE_S")

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in ("production", "prod")

    def problems(self) -> list[str]:
        """Misconfigurations that must stop a production start (fail fast instead of running insecure)."""
        out: list[str] = []
        try:
            from cryptography.fernet import Fernet
            Fernet(self.secret_key.encode())
        except (ValueError, TypeError):
            out.append("PRILAVOK_SECRET_KEY: нужен ключ Fernet (шифрование токенов магазинов)")
        if len(self.admin_token) < 24:
            out.append("PRILAVOK_ADMIN_TOKEN: нужен случайный токен не короче 24 символов")
        if not self.public_base_url.startswith("https://"):
            out.append("PRILAVOK_PUBLIC_URL: в production только https://")
        if any(len(k) < 24 for k in self.parsed_client_keys()):
            out.append("PRILAVOK_CLIENT_KEYS: ключи MCP-клиентов должны быть не короче 24 символов")
        if not self.webhook_ip_check:
            out.append("YOOKASSA_WEBHOOK_IP_CHECK: в production проверка источника уведомлений обязательна")
        return out

    def parsed_client_keys(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for part in self.client_keys.split(","):
            if ":" in part:
                name, key = part.split(":", 1)
                if name.strip() and key.strip():
                    out[key.strip()] = name.strip()
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
