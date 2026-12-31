"""WP3 cross-service analysis input contract and small shared helpers.

Pure standard-library module used by crawler, API and outbox drain so the
canonical analysis hash (`news-analysis-input-v1`) is computed in one place.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import random
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

HASH_VERSION = "news-analysis-input-v1"
PAYLOAD_VERSION = 1
LEGACY_PAYLOAD_VERSION = 1
ORDERED_PAYLOAD_VERSION = 2
EVENT_SCHEMA_VERSION = 1
DEFAULT_NAMESPACE = "news"
CAPABILITIES_PATH = "/v1/ingest/capabilities"
READINESS_PATH = "/v1/ingest/readiness"
DEFAULT_MAX_BATCH_BYTES = 6291456
DEFAULT_MAX_EVENT_BYTES = 6291456
RECEIVER_MAX_BODY_BYTES = 8388608
NAMESPACE_ENV = "NEWS_NAMESPACE"
_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def format_utc(value: dt.datetime | None = None) -> str:
    """Format an aware datetime as RFC3339 UTC with millisecond precision."""
    current = value or utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    current = current.astimezone(dt.timezone.utc)
    return current.strftime("%Y-%m-%dT%H:%M:%S.") + f"{current.microsecond // 1000:03d}Z"


def parse_utc(value: str | None) -> dt.datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def validate_namespace(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        raw = DEFAULT_NAMESPACE
    if not _NAMESPACE_RE.match(raw):
        raise ValueError(
            "NEWS_NAMESPACE/namespace 只能包含字母、数字、下划线、点与短横线，长度 1-64"
        )
    return raw


def get_namespace() -> str:
    return validate_namespace(os.getenv(NAMESPACE_ENV, DEFAULT_NAMESPACE))


def new_id() -> str:
    return uuid.uuid4().hex


def encode_ingest_batch(events: list[dict[str, Any]]) -> bytes:
    """Serialize the WP2 ingest envelope to the exact HTTP request bytes.

    Both byte-budget accounting and the actual POST body use this one
    function so measurements can never diverge from what is sent.
    """
    return json.dumps(
        {"schema_version": EVENT_SCHEMA_VERSION, "events": events},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_json(payload: Any) -> str:
    """Deterministic JSON used by the analysis hash and per-part hashes."""
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _sha256_prefixed(material: str) -> str:
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def effective_title(title: str | None, list_title: str | None) -> str:
    return str(title or list_title or "")


def effective_body(content: str | None, raw_content: str | None) -> str:
    raw = "" if raw_content is None else str(raw_content)
    if raw != "":
        return raw
    return "" if content is None else str(content)


def analysis_input_parts(
    *,
    source: str,
    title: str | None,
    list_title: str | None,
    content: str | None,
    raw_content: str | None,
    publish_time: str | None,
    publish_time_utc: str | None,
) -> dict[str, str]:
    """Return per-group input hashes (no plaintext title/body is stored)."""
    head = effective_title(title, list_title)
    body = effective_body(content, raw_content)
    published = str(publish_time or "")
    published_utc = str(publish_time_utc or "")
    return {
        "title": _sha256_prefixed(canonical_json({"title": head})),
        "body": _sha256_prefixed(canonical_json({"body": body})),
        "published_at": _sha256_prefixed(
            canonical_json(
                {"published_at": published, "published_at_utc": published_utc}
            )
        ),
        "source": _sha256_prefixed(canonical_json({"source": str(source)})),
    }


def compute_analysis_snapshot(
    *,
    namespace: str | None,
    source: str,
    title: str | None,
    list_title: str | None,
    content: str | None,
    raw_content: str | None,
    publish_time: str | None,
    publish_time_utc: str | None,
) -> dict[str, Any]:
    """Compute the news-analysis-input-v1 hash and input parts.

    Canonical payload (sorted-key compact UTF-8 JSON):
    {"body":..., "namespace":..., "published_at":..., "published_at_utc":...,
     "source":..., "title":..., "v":1}
    where title falls back to list_title and body prefers non-empty raw_content.
    """
    ns = validate_namespace(namespace)
    head = effective_title(title, list_title)
    body = effective_body(content, raw_content)
    payload = {
        "v": 1,
        "namespace": ns,
        "source": str(source),
        "title": head,
        "body": body,
        "published_at": str(publish_time or ""),
        "published_at_utc": str(publish_time_utc or ""),
    }
    content_hash = _sha256_prefixed(canonical_json(payload))
    parts = analysis_input_parts(
        source=source,
        title=title,
        list_title=list_title,
        content=content,
        raw_content=raw_content,
        publish_time=publish_time,
        publish_time_utc=publish_time_utc,
    )
    return {
        "content_hash": content_hash,
        "hash_version": HASH_VERSION,
        "input_parts": parts,
    }


_URL_CHAR = r"(?:[^\s\"'<>，。；：！？、（）【】「」『』《》,;]|[,;](?=[A-Za-z0-9._~:/?#@!$&'()*+=%-]))"
_URL_RE = re.compile(r"https?://" + _URL_CHAR + r"+", re.IGNORECASE)
_REL_URL_QUERY_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/])"
    r"(?://|(?:[A-Za-z0-9._~-]+/)+|/)"
    r"(?!/)[^\s\"'<>，。；：！？、（）【】「」『』《》,;?]*"
    r"\?" + _URL_CHAR + r"*"
)
_HEADER_COOKIE_RE = re.compile(r"(?i)\b(set-cookie|cookie)\s*[:=][^\n]*")
_HEADER_AUTH_RE = re.compile(
    r"(?i)\b((?:proxy-)?authorization|x-api-key|x-auth-token|x-csrf-token|"
    r"x-access-token|x-refresh-token|x-session-token|x-secret|api-key)"
    r"\s*[:=]\s*([^\n]*)"
)
_HEADER_TRAILING_FIELD_RE = re.compile(
    r"\s+([A-Za-z_][A-Za-z0-9_.-]*)\s*[=:]"
)
_HEADER_TRAILING_FIELDS = frozenset(
    {
        "status",
        "host",
        "method",
        "path",
        "url",
        "uri",
        "error",
        "code",
        "request_id",
        "req_id",
        "elapsed",
        "latency",
        "remote_addr",
        "user_agent",
        "size",
        "bytes",
        "duration_ms",
    }
)
_BEARER_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+[^\s\"',;}\]]+")
_SENSITIVE_KEY_WORD = (
    r"(?:passwords?|pass[_-]?words?|passwd|pwd|secrets?|tokens?|"
    r"api[_-]?keys?|access[_-]?keys?|credentials?)"
)
_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])"
    r"(([\"']?)([A-Za-z0-9_.-]*?" + _SENSITIVE_KEY_WORD + r")\2\s*[=:]\s*)"
    r"(\"[^\"]*\"?|'[^']*'?|[^\s,;&}\]\"'<>]+)"
)
_KEYLIKE_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{6,}\b")
_SENSITIVE_PARTS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "secrets",
        "token",
        "tokens",
        "apikey",
        "accesskey",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "cookies",
    }
)
_SENSITIVE_SUFFIXES = (
    "passwords",
    "password",
    "passwd",
    "secrets",
    "secret",
    "tokens",
    "token",
    "credentials",
    "credential",
    "apikeys",
    "apikey",
    "accesskeys",
    "accesskey",
)
_MATRIX_SECRET_NAMES = frozenset(
    {"jsessionid", "sessionid", "phpsessid", "aspsessionid", "sid"}
)


def is_sensitive_field_name(name: object) -> bool:
    """Return True for secret-like field/header names without matching ordinary words."""
    raw = str(name or "")
    if not raw:
        return False
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    parts = [part for part in re.split(r"[^a-z0-9]+", spaced.lower()) if part]
    if not parts:
        return False
    if any(part in _SENSITIVE_PARTS for part in parts):
        return True
    normalized = "_".join(parts)
    if re.search(r"(?:^|_)(?:api|access)_?key(?:$|_)", normalized):
        return True
    compact = normalized.replace("_", "")
    return any(compact.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES)


def _strip_control_chars(value: object) -> str:
    text = str(value if value is not None else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        ch if ch == "\n" or (ord(ch) >= 0x20 and ord(ch) != 0x7F) else " "
        for ch in text
    )


def _redact_header_values(text: str) -> str:
    text = _HEADER_COOKIE_RE.sub(lambda m: f"{m.group(1)}<redacted>", text)

    def _redact_auth(match: re.Match[str]) -> str:
        name = match.group(1)
        value = match.group(2)
        split_at: int | None = None
        for trailing in _HEADER_TRAILING_FIELD_RE.finditer(value):
            if trailing.group(1).lower() in _HEADER_TRAILING_FIELDS:
                split_at = trailing.start()
                break
        if split_at is None:
            return f"{name}<redacted>"
        return f"{name}<redacted>{value[split_at:]}"

    return _HEADER_AUTH_RE.sub(_redact_auth, text)


def _redact_secret_match(match: re.Match[str]) -> str:
    if not is_sensitive_field_name(match.group(3)):
        return match.group(0)
    return match.group(1) + "<redacted>"


def _redact_query_string(query: str) -> str:
    if not query:
        return ""
    redacted: list[str] = []
    for part in re.split(r"[&;]", query):
        if not part:
            continue
        key, sep, _value = part.partition("=")
        if sep and key:
            redacted.append(f"{key}=<redacted>")
        else:
            redacted.append("<redacted>")
    return "&".join(redacted)


def _redact_path_matrix_params(path: str) -> str:
    if ";" not in path:
        return path
    segments: list[str] = []
    for segment in path.split("/"):
        if ";" not in segment:
            segments.append(segment)
            continue
        pieces = segment.split(";")
        out = [pieces[0]]
        for piece in pieces[1:]:
            if not piece:
                out.append(piece)
                continue
            key, sep, _value = piece.partition("=")
            if is_sensitive_field_name(key) or key.lower() in _MATRIX_SECRET_NAMES:
                out.append(f"{key}=<redacted>" if sep else "<redacted>")
            else:
                out.append(piece)
        segments.append(";".join(out))
    return "/".join(segments)


_PLAIN_HOST_RE = re.compile(
    r"^(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+?)(?::\d+)?$"
)


def _strip_authority_userinfo(text: str) -> str:
    if "://" not in text:
        return text
    scheme, rest = text.split("://", 1)
    ends = [index for index in (rest.find("/"), rest.find("?"), rest.find("#")) if index >= 0]
    end = min(ends) if ends else len(rest)
    head, tail = rest[:end], rest[end:]
    if "@" in head:
        head = head.rsplit("@", 1)[-1]
        return f"{scheme}://{head}{tail}"
    # Malformed userinfo such as "https://user:pass?@host/path": the query or
    # fragment marker appears before the @. Only treat it as userinfo when the
    # prefix is not a plausible host, so a valid URL like
    # "https://example.com?email=user@example.com" keeps its host and query.
    if tail[:2] in ("?@", "#@"):
        if not _PLAIN_HOST_RE.match(head):
            return f"{scheme}://{tail[2:]}"
    return text

def _sanitize_url_fallback(text: str) -> str:
    base = text.split("#", 1)[0]
    query = ""
    if "?" in base:
        base, raw_query = base.split("?", 1)
        query = "?" + _redact_query_string(raw_query)
    if "://" in base:
        scheme, rest = base.split("://", 1)
        if "/" in rest:
            authority, tail = rest.split("/", 1)
            base = (
                scheme
                + "://"
                + authority
                + "/"
                + _redact_path_matrix_params(tail)
            )
        else:
            base = scheme + "://" + rest
    else:
        base = _redact_path_matrix_params(base)
    return base + query


def sanitize_url_for_log(value: object, *, limit: int = 500) -> str:
    """Keep scheme/host/port/path for troubleshooting, redact everything secret.

    Userinfo is dropped (including malformed strings whose @ appears after ?/#),
    every query value (or bare query item) becomes <redacted>, matrix parameters
    such as ;jsessionid= are redacted in the path, and fragments are removed.
    Relative URLs keep their path. Path segments themselves stay visible for
    diagnostics unless they are known session parameters.
    """
    text = re.sub(r"\s+", " ", _strip_control_chars(value)).strip()
    if not text:
        return ""
    text = _strip_authority_userinfo(text)
    try:
        parts = urlsplit(text)
    except ValueError:
        cleaned = _sanitize_url_fallback(text)
    else:
        netloc = parts.netloc.rsplit("@", 1)[-1] if parts.netloc else ""
        query = _redact_query_string(parts.query)
        path = _redact_path_matrix_params(parts.path)
        prefix = f"{parts.scheme}:" if parts.scheme else ""
        if netloc:
            cleaned = f"{prefix}//{netloc}{path}"
        else:
            cleaned = f"{prefix}{path}"
        if query:
            cleaned += f"?{query}"
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 3] + "..."
    return cleaned


def sanitize_log_text(value: object, *, limit: int = 300) -> str:
    """Scrub secrets/credential headers in log text while keeping URL hosts."""
    text = _strip_control_chars(value)
    text = _redact_header_values(text)
    text = _BEARER_RE.sub("<redacted>", text)
    text = _URL_RE.sub(
        lambda m: sanitize_url_for_log(m.group(0), limit=max(limit, 120)),
        text,
    )
    text = _REL_URL_QUERY_RE.sub(
        lambda m: sanitize_url_for_log(m.group(0), limit=max(limit, 120)),
        text,
    )
    text = _SECRET_RE.sub(_redact_secret_match, text)
    text = _KEYLIKE_RE.sub("<redacted>", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def header_value(headers: Any, name: str) -> str | None:
    """Case-insensitive header lookup for HTTPMessage-like or plain dict headers."""
    if not headers:
        return None
    target = name.lower()
    try:
        items = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if str(key).lower() == target:
            return str(value)
    return None


def sanitize_error_summary(value: object, *, limit: int = 300) -> str:
    """Strip control chars, credential headers, tokens, URLs and secrets."""
    text = _strip_control_chars(value)
    text = _redact_header_values(text)
    text = _BEARER_RE.sub("<redacted>", text)
    text = _URL_RE.sub("<url>", text)
    text = _REL_URL_QUERY_RE.sub(
        lambda m: sanitize_url_for_log(m.group(0), limit=max(limit, 120)),
        text,
    )
    text = _SECRET_RE.sub(_redact_secret_match, text)
    text = _KEYLIKE_RE.sub("<redacted>", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text

def backoff_delay(
    attempt: int,
    base_seconds: float,
    max_seconds: float,
    rng: random.Random | None = None,
    jitter_ratio: float = 0.2,
) -> float:
    """Exponential backoff with bounded multiplicative jitter."""
    step = max(1, int(attempt))
    base = max(0.0, float(base_seconds))
    cap = max(base, float(max_seconds))
    raw = min(cap, base * (2 ** (step - 1)))
    generator = rng or random.Random()
    ratio = max(0.0, min(1.0, float(jitter_ratio)))
    jittered = raw * (1.0 + generator.uniform(-ratio, ratio))
    return max(0.0, min(cap, jittered))
