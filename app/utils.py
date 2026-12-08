"""Small shared helpers."""
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def utcnow_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_domain(value):
    """Return a bare lowercase hostname (no scheme, www, path or port) or None if invalid."""
    if not value:
        return None
    v = str(value).strip().lower()
    if "://" in v:
        v = urlparse(v).hostname or ""
    v = v.split("/")[0].split(":")[0].strip(".")
    if v.startswith("www."):
        v = v[4:]
    if len(v) > 253 or not _DOMAIN_RE.match(v):
        return None
    return v


def host_of(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def domain_matches(host, domain):
    return bool(host) and (host == domain or host.endswith("." + domain))


def slugify(text, max_len=60):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(s) > max_len:
        s = s[:max_len].rsplit("-", 1)[0] or s[:max_len]
    return s or "page"
