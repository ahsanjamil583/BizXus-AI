import json
import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

# Values that have been published in this repository, shipped in .env.example, or are
# common throwaway placeholders. Any of them means the signing key is public knowledge,
# so tokens and OTP hashes derived from it are forgeable.
PUBLIC_JWT_SECRETS = frozenset(
    {
        "",
        "secret",
        "changeme",
        "change-this-secret",
        "replace_with_a_strong_random_secret",
        "bizxusai_live_2026_super_secure_key_948275193746",
    }
)

MIN_JWT_SECRET_LENGTH = 32
NVIDIA_NANO_OMNI_CHAT_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"


@lru_cache
def _ephemeral_signing_key() -> str:
    """One random key per process, standing in for an unset JWT_SECRET_KEY."""
    return secrets.token_urlsafe(48)

# How a wallet gateway behaves. `simulator` and `mock_otp` are both local stand-ins that
# move no money; they differ only in what the customer does (a fake hosted page versus an
# emailed code). Neither may run in production.
GATEWAY_MODES = frozenset({"simulator", "mock_otp", "sandbox", "live"})
MOCK_GATEWAY_MODES = frozenset({"simulator", "mock_otp"})


class Settings(BaseSettings):
    app_name: str = "BizxusAI API"
    app_env: str = "development"
    debug: bool = True
    api_v1_prefix: str = "/api/v1"

    host: str = "0.0.0.0"
    port: int = 8000

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "bizxus_ai"
    mongodb_server_selection_timeout_ms: int = Field(default=10000, ge=1000, le=120000)
    # Opt in on every server sharing platform data. Refuse an accidentally local
    # database or a per-process signing key rather than appearing to share accounts.
    multi_instance_mode: bool = False

    jwt_secret_key: str = ""
    report_scheduler_enabled: bool = False
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7

    default_admin_full_name: str = ""
    default_admin_email: str = ""
    default_admin_phone: str = ""
    default_admin_password: str = ""

    bcrypt_rounds: int = 12

    chroma_host: str = "localhost"
    chroma_port: int = 8001
    chroma_persist_directory: str = "./chroma-data"
    chroma_mode: Literal["persistent", "http"] = "persistent"
    chroma_ssl: bool = False
    chroma_auth_token: str = ""
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    nvidia_api_key: str = ""
    nvidia_model: str = NVIDIA_NANO_OMNI_CHAT_MODEL
    ai_settings_encryption_key: str = ""
    whatsapp_voice_stt_model: str = "whisper-large-v3-turbo"

    whatsapp_provider: str = "mock"
    whatsapp_log_retention_days: int = 180
    whatsapp_verify_token: str = "bizxus-whatsapp-verify"
    backend_public_url: str = ""
    # Where the Baileys bridge serves its pairing pages. The dashboard turns this into a
    # per-business link the owner clicks to scan their QR, so it must be an address the
    # owner's browser can reach, not the address the API uses.
    whatsapp_bridge_public_url: str = "http://localhost:3005"
    # Shared secret the bridge presents to fetch the businesses it should connect. Without
    # it every new business needs a hand-edited bridge .env and a restart. It hands out
    # per-tenant bridge tokens, so it is operator infrastructure: leave it empty and the
    # discovery endpoint stays disabled.
    whatsapp_bridge_admin_key: str = ""

    # A WhatsApp sender's number is asserted by the provider, but the number stored on a
    # customer account is whatever that account typed in. Requiring the account to have
    # verified the number stops an unverified claim from handing a stranger's WhatsApp
    # messages control of that account's cart. Relax it only for a local demo.
    whatsapp_cart_link_requires_verified_phone: bool = True

    sms_provider: str = "mock"
    sms_api_key: str = ""
    sms_http_url: str = ""
    sms_sender_id: str = "BizXusAI"

    otp_code_length: int = 6
    otp_expire_minutes: int = Field(default=10, validation_alias=AliasChoices("OTP_EXPIRE_MINUTES", "OTP_EXPIRY_MINUTES"))
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 30
    otp_demo_code: str = "123456"
    otp_demo_mode: bool = False
    otp_return_code_in_response: bool = True

    email_provider: str = "smtp"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = "BizXusAI"

    frontend_base_url: str = "http://localhost:5173"
    stripe_secret_key: str = ""
    stripe_publishable_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_currency: str = "pkr"
    stripe_success_path: str = "/customer/orders/{orderId}?payment=stripe_success"
    stripe_cancel_path: str = "/customer/orders/{orderId}?payment=stripe_cancelled"
    stripe_unpaid_reservation_minutes: int = Field(default=30, ge=1, le=1440)
    stripe_reconciliation_enabled: bool = True
    stripe_reconciliation_interval_seconds: int = Field(default=60, ge=5, le=3600)
    stripe_minimum_amounts: Annotated[dict[str, float], NoDecode] = Field(default_factory=dict)

    @field_validator("stripe_minimum_amounts", mode="before")
    @classmethod
    def parse_stripe_minimum_amounts(cls, value):
        if value is None or value == "":
            return {}
        if isinstance(value, str):
            parsed = json.loads(value)
        else:
            parsed = value
        if not isinstance(parsed, dict):
            raise ValueError("STRIPE_MINIMUM_AMOUNTS must be a JSON object mapping currency codes to numbers.")
        return {str(k).strip().upper(): float(v) for k, v in parsed.items() if str(k).strip()}

    @field_validator("stripe_secret_key")
    @classmethod
    def require_stripe_test_key(cls, value):
        if value and not value.startswith(("sk_test_", "rk_test_")):
            raise ValueError("BIZXUS accepts Stripe test/sandbox secret keys only.")
        return value

    @property
    def stripe_test_ready(self) -> bool:
        return self.stripe_secret_key.startswith(("sk_test_", "rk_test_"))

    # --- Pakistani payment gateways -------------------------------------------------
    # Both are hosted-checkout gateways: the customer is redirected to the gateway, pays,
    # and is returned to a callback that carries a signed result.
    #
    # `mode` selects where that redirect goes:
    #   simulator - a local page that mimics the gateway, so the whole flow is testable
    #               before merchant onboarding issues real credentials
    #   sandbox   - the gateway's own test environment
    #   live      - production
    # sandbox and live both require real credentials; without them the mode falls back to
    # the simulator rather than sending customers to a gateway that will reject them.
    jazzcash_mode: str = "simulator"
    jazzcash_merchant_id: str = ""
    jazzcash_password: str = ""
    jazzcash_integrity_salt: str = ""

    easypaisa_mode: str = "simulator"
    easypaisa_store_id: str = ""
    easypaisa_hash_key: str = ""
    easypaisa_account_number: str = ""

    # Where a gateway sends the customer back. Must be reachable by their browser, and by
    # the gateway's servers for server-to-server confirmations.
    payment_return_path: str = "/customer/orders/{orderId}?payment={status}"

    # --- Mock OTP wallet payments (academic/demo mode) ------------------------------
    # A gateway in `mock_otp` mode takes no redirect and moves no money: the customer
    # enters a mobile number, a fresh random code is emailed to the address on their
    # account, and entering it settles the order. It exists so the payment flow can be
    # demonstrated end to end without merchant onboarding, and the settings validator
    # refuses to let it run in production.
    payment_otp_expire_minutes: int = 5
    payment_otp_max_attempts: int = 3
    payment_otp_resend_cooldown_seconds: int = 60
    payment_otp_max_resends: int = 3

    local_upload_dir: str = "./uploads"
    upload_storage_provider: Literal["local", "gridfs", "auto"] = "auto"
    temp_upload_dir: str = "./uploads/temp"
    log_dir: str = "../logs"
    log_level: str = "INFO"
    backup_dir: str = "./backups"

    app_version: str = "0.32.0"
    build_label: str = "phase-32-critical-bug-fixes"
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 300
    # Addresses of proxies whose X-Forwarded-For may be believed, or "*" to trust
    # whatever is in front of the app. Empty means trust nothing, which is correct for a
    # directly exposed server: without this the rate limiter keys on the proxy's own
    # address, so every user behind a load balancer shares one bucket and a single
    # script can exhaust the login limit for everybody.
    trusted_proxy_ips: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Daily ceiling on billed AI replies per tenant; 0 disables the cap.
    ai_daily_message_cap: int = 300

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("trusted_proxy_ips", mode="before")
    @classmethod
    def split_trusted_proxy_ips(cls, value):
        if value is None or isinstance(value, list):
            return value or []
        return [entry.strip() for entry in str(value).split(",") if entry.strip()]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value):
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("debug", mode="before")
    @classmethod
    def parse_debug(cls, value):
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes", "on", "debug", "development"}:
                return True
            if normalized in {"false", "0", "no", "off", "release", "production"}:
                return False
        return value

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_app_env(cls, value):
        normalized = str(value or "development").strip().lower()
        if normalized in {"dev", "development", "local"}:
            return "development"
        if normalized in {"test", "testing"}:
            return "test"
        if normalized in {"prod", "production", "release"}:
            return "production"
        return normalized

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value):
        normalized = str(value or "INFO").strip().upper()
        return normalized if normalized in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "INFO"

    @field_validator("jazzcash_mode", "easypaisa_mode", mode="before")
    @classmethod
    def normalize_gateway_mode(cls, value):
        normalized = str(value or "simulator").strip().lower()
        return normalized if normalized in GATEWAY_MODES else "simulator"

    @field_validator("whatsapp_provider", mode="before")
    @classmethod
    def normalize_whatsapp_provider(cls, value):
        normalized = str(value or "mock").strip().lower()
        return normalized if normalized in {"mock", "baileys"} else "mock"

    @field_validator("frontend_base_url", "backend_public_url", "whatsapp_bridge_public_url", mode="before")
    @classmethod
    def normalize_base_url(cls, value):
        return str(value or "").strip().rstrip("/")

    @field_validator("chroma_persist_directory", "local_upload_dir", "temp_upload_dir", "log_dir", "backup_dir", mode="after")
    @classmethod
    def resolve_data_path(cls, value: str) -> str:
        """Anchor data directories to the backend package, not the working directory.

        These defaulted to "./chroma-data" and friends, so starting the API from the repo
        root instead of backend/ silently created a second vector store and upload tree.
        Absolute paths in the environment are respected as-is.
        """
        path = Path(str(value or "").strip())
        if path.is_absolute():
            return str(path)
        backend_root = Path(__file__).resolve().parents[2]
        return str((backend_root / path).resolve())

    @property
    def jazzcash_configured(self) -> bool:
        return bool(self.jazzcash_merchant_id and self.jazzcash_password and self.jazzcash_integrity_salt)

    @property
    def easypaisa_configured(self) -> bool:
        return bool(self.easypaisa_store_id and self.easypaisa_hash_key)

    @property
    def effective_jazzcash_mode(self) -> str:
        """Never send a customer to a gateway that cannot accept the request."""
        if self.jazzcash_mode in {"sandbox", "live"} and not self.jazzcash_configured:
            return "simulator"
        return self.jazzcash_mode

    @property
    def effective_easypaisa_mode(self) -> str:
        if self.easypaisa_mode in {"sandbox", "live"} and not self.easypaisa_configured:
            return "simulator"
        return self.easypaisa_mode

    @property
    def jwt_secret_is_public(self) -> bool:
        """True when the signing key is a known placeholder or too short to be safe."""
        return self.jwt_secret_key in PUBLIC_JWT_SECRETS or len(self.jwt_secret_key) < MIN_JWT_SECRET_LENGTH

    @property
    def signing_key(self) -> str:
        """The key actually used to sign tokens, OTP hashes and signed upload URLs.

        Production refuses to start on a placeholder, so there this is always the
        configured key. Outside production the configured key may be empty — and PyJWT
        will happily sign with an empty key, which makes every token forgeable by
        anyone holding this source. Rather than sign with nothing, fall back to a
        random key generated once per process: sessions then end when the server
        restarts, which is the correct trade for a key nobody has set.
        """
        if self.jwt_secret_is_public:
            return _ephemeral_signing_key()
        return self.jwt_secret_key

    @property
    def mongodb_is_remote(self) -> bool:
        if self.mongodb_uri.startswith("mongodb+srv://"):
            return True
        authority = self.mongodb_uri.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1]
        local_hosts = {"localhost", "127.0.0.1", "mongo", "[::1]"}
        hosts = [entry[:entry.index("]") + 1] if entry.startswith("[") and "]" in entry
                 else entry.split(":", 1)[0] for entry in authority.split(",")]
        return any(host.lower() not in local_hosts for host in hosts)

    @property
    def effective_upload_storage_provider(self) -> str:
        if self.upload_storage_provider != "auto":
            return self.upload_storage_provider
        return "gridfs" if self.multi_instance_mode or self.mongodb_is_remote else "local"

    @field_validator("mongodb_uri", mode="before")
    @classmethod
    def validate_mongodb_uri(cls, value):
        uri = str(value or "").strip()
        if not uri.startswith(("mongodb://", "mongodb+srv://")):
            raise ValueError("MONGODB_URI must be an explicit mongodb:// or mongodb+srv:// connection string.")
        return uri

    @field_validator("mongodb_db_name", mode="before")
    @classmethod
    def validate_mongodb_db_name(cls, value):
        name = str(value or "").strip()
        if not name or any(char in name for char in '/\\ ."$\x00'):
            raise ValueError("MONGODB_DB_NAME must be a non-empty database name (normally bizxus_ai).")
        return name

    @model_validator(mode="after")
    def enforce_production_safety(self):
        if self.multi_instance_mode:
            if not self.mongodb_is_remote:
                raise ValueError("MULTI_INSTANCE_MODE requires a remote MONGODB_URI; local MongoDB would split platform data.")
            if self.jwt_secret_is_public:
                raise ValueError(
                    "MULTI_INSTANCE_MODE requires a private JWT_SECRET_KEY of at least 32 characters, "
                    "with the same JWT_SECRET_KEY and JWT_ALGORITHM on every backend."
                )
        if self.app_env == "production":
            if self.debug:
                raise ValueError("DEBUG must be false in production.")
            if self.jwt_secret_key in PUBLIC_JWT_SECRETS:
                raise ValueError(
                    "JWT_SECRET_KEY is a known placeholder value and is public. Generate a private one, "
                    "for example: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
                )
            if len(self.jwt_secret_key) < MIN_JWT_SECRET_LENGTH:
                raise ValueError(f"JWT_SECRET_KEY must be at least {MIN_JWT_SECRET_LENGTH} characters in production.")
            if self.bcrypt_rounds < 12:
                raise ValueError("BCRYPT_ROUNDS must be at least 12 in production.")
            for gateway in ("jazzcash", "easypaisa"):
                mode = getattr(self, f"{gateway}_mode")
                if mode == "live" and not getattr(self, f"{gateway}_configured"):
                    raise ValueError(
                        f"{gateway.upper()} is set to live but its credentials are missing, so it would "
                        "silently fall back to the local payment simulator."
                    )
                if mode == "mock_otp":
                    raise ValueError(
                        f"{gateway.upper()}_MODE is 'mock_otp', which settles orders on an emailed code "
                        "without taking any money. It is for local development and demos only. Set it to "
                        "'sandbox' or 'live' with real credentials before running in production."
                    )
            if self.otp_demo_mode:
                raise ValueError(
                    "OTP_DEMO_MODE is on, which makes every OTP the fixed demo code. Anyone could then reset "
                    "any account's password. It is for local development and demos only; set it to false."
                )
            if not self.stripe_webhook_secret and self.stripe_secret_key:
                raise ValueError("STRIPE_WEBHOOK_SECRET is required in production when Stripe is enabled.")
        return self


def warn_about_insecure_settings() -> None:
    """Log configuration that is tolerable locally but unsafe once reachable.

    Called from application startup rather than at import time, because settings are
    built before logging is configured and a warning emitted then would be discarded.
    """
    if settings.jwt_secret_is_public:
        logger.warning(
            "JWT_SECRET_KEY is unset, a placeholder, or shorter than %s characters. Using a temporary process key; "
            "sessions will not survive restarts or work across backend instances. Configure the same private "
            "JWT_SECRET_KEY on every backend and enable MULTI_INSTANCE_MODE for shared deployments.",
            MIN_JWT_SECRET_LENGTH,
        )
    if settings.app_env == "production" and settings.sms_provider == "mock":
        logger.warning(
            "SMS_PROVIDER is 'mock' in production. Phone OTPs are recorded as sent but never delivered, so "
            "phone login, phone verification and phone password reset cannot be completed by any user."
        )
    if settings.stripe_secret_key and not settings.stripe_webhook_secret:
        logger.warning("STRIPE_WEBHOOK_SECRET is not set, so all Stripe webhooks will be rejected.")
    if settings.rate_limit_enabled is False:
        logger.info("Rate limiting is disabled. Public AI chat and order endpoints are unthrottled.")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
