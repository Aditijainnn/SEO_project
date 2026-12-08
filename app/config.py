"""Environment-driven configuration."""
import os
import secrets


def _bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


COUNTRIES = {
    "US": "United States",
    "GB": "United Kingdom",
    "IN": "India",
    "CA": "Canada",
    "AU": "Australia",
    "DE": "Germany",
    "FR": "France",
    "ES": "Spain",
    "NL": "Netherlands",
    "BR": "Brazil",
    "SG": "Singapore",
    "AE": "United Arab Emirates",
    "ZA": "South Africa",
    "JP": "Japan",
}


def load_config(overrides=None):
    env = os.environ.get("APP_ENV", "development").lower()
    production = env == "production"

    cfg = {
        "ENV": env,
        "SECRET_KEY": os.environ.get("SECRET_KEY", ""),
        "DATABASE_PATH": os.environ.get("DATABASE_PATH", "data/rankseo.db"),
        "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
        "ANTHROPIC_MODEL": os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        # auto: live when a key exists, otherwise demo. live: require a key. demo: never call the API.
        "LLM_MODE": os.environ.get("LLM_MODE", "auto").lower(),
        "ENABLE_WEB_SEARCH": _bool("ENABLE_WEB_SEARCH", True),
        "LLM_TIMEOUT": _int("LLM_TIMEOUT", 90),
        "COOKIE_SECURE": _bool("COOKIE_SECURE", production),
        "SESSION_DAYS": _int("SESSION_DAYS", 7),
        "TRUST_PROXY_HOPS": _int("TRUST_PROXY_HOPS", 0),
        "TRUST_CF_HEADER": _bool("TRUST_CF_HEADER", False),
        "MAX_REPORTS_PER_DAY": _int("MAX_REPORTS_PER_DAY", 25),
        "MAX_PROMPTS": _int("MAX_PROMPTS", 12),
        "JOB_WORKERS": _int("JOB_WORKERS", 4),
        "JOB_SYNC": False,
        "ALLOW_SIGNUP": _bool("ALLOW_SIGNUP", True),
        "MAX_CONTENT_LENGTH": 64 * 1024,
    }
    if overrides:
        cfg.update(overrides)

    if cfg["LLM_MODE"] not in {"auto", "live", "demo"}:
        raise RuntimeError("LLM_MODE must be auto, live or demo.")
    if cfg["LLM_MODE"] == "live" and not cfg["ANTHROPIC_API_KEY"]:
        raise RuntimeError("LLM_MODE=live requires ANTHROPIC_API_KEY.")

    if not cfg["SECRET_KEY"]:
        if production:
            raise RuntimeError("SECRET_KEY must be set when APP_ENV=production.")
        cfg["SECRET_KEY"] = secrets.token_hex(32)  # sessions reset on restart in development
    elif production and len(cfg["SECRET_KEY"]) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 characters in production.")

    return cfg
