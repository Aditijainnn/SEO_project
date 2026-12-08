"""Thin client for the Anthropic Messages API (no SDK dependency).

`ask` returns the answer text plus any web sources the model cited. When no API key is
configured the client reports live=False and callers switch to their offline/demo paths.
"""
import json
import logging
import time
from dataclasses import dataclass, field

import requests

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
RETRY_STATUSES = {429, 500, 502, 503, 529}


class LLMError(Exception):
    """Raised with a message that is safe to show to the user."""


@dataclass
class LLMResponse:
    text: str
    sources: list = field(default_factory=list)  # [{"url": ..., "title": ...}]


class LLMClient:
    def __init__(self, cfg):
        self.key = cfg.get("ANTHROPIC_API_KEY") or ""
        self.live = bool(self.key) and cfg.get("LLM_MODE") != "demo"
        self.model = cfg.get("ANTHROPIC_MODEL")
        self.web_search = bool(cfg.get("ENABLE_WEB_SEARCH"))
        self.timeout = cfg.get("LLM_TIMEOUT", 90)
        self.backoff = 1.5

    # -- public ---------------------------------------------------------------------------
    def ask(self, prompt, system=None, max_tokens=1200, web_search=False):
        if not self.live:
            raise LLMError("No AI provider is configured on this server.")

        messages = [{"role": "user", "content": prompt}]
        body = {"model": self.model, "max_tokens": max_tokens, "messages": messages}
        if system:
            body["system"] = system
        if web_search and self.web_search:
            body["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]

        texts, sources = [], []
        for _ in range(3):  # a server-side search turn can pause; continue it a couple of times
            data = self._post(body)
            content = data.get("content") or []
            text, found = self._extract(content)
            texts.append(text)
            sources.extend(found)
            if data.get("stop_reason") == "pause_turn":
                messages = messages + [{"role": "assistant", "content": content}]
                body["messages"] = messages
                continue
            break

        answer = "".join(texts).strip()
        if not answer:
            raise LLMError("The AI provider returned an empty answer.")
        return LLMResponse(answer, _dedupe(sources))

    def ask_json(self, prompt, system=None, max_tokens=1800):
        resp = self.ask(prompt, system=system, max_tokens=max_tokens)
        data = extract_json(resp.text)
        if not isinstance(data, dict):
            raise LLMError("The AI provider returned an unreadable result. Try again.")
        return data

    # -- internals ------------------------------------------------------------------------
    def _post(self, body):
        headers = {
            "x-api-key": self.key,
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }
        for attempt in range(3):
            try:
                r = requests.post(API_URL, headers=headers, json=body, timeout=self.timeout)
            except requests.RequestException as exc:
                log.warning("Anthropic request failed: %s", exc.__class__.__name__)
                time.sleep(self.backoff * (2 ** attempt))
                continue
            if r.status_code in RETRY_STATUSES:
                time.sleep(self.backoff * (2 ** attempt))
                continue
            if r.status_code in (401, 403):
                raise LLMError("The AI provider rejected the server's API key.")
            if r.status_code >= 400:
                log.warning("Anthropic error %s: %s", r.status_code, r.text[:300])
                raise LLMError(f"The AI provider returned an error ({r.status_code}).")
            try:
                return r.json()
            except ValueError:
                raise LLMError("The AI provider returned an unreadable response.")
        raise LLMError("The AI provider is busy or unreachable. Try again in a minute.")

    @staticmethod
    def _extract(content):
        parts, sources = [], []
        for block in content:
            kind = block.get("type")
            if kind == "text":
                parts.append(block.get("text", ""))
                for cite in block.get("citations") or []:
                    if cite.get("url"):
                        sources.append({"url": cite["url"], "title": cite.get("title") or ""})
            elif kind == "web_search_tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    for item in inner:
                        if item.get("type") == "web_search_result" and item.get("url"):
                            sources.append({"url": item["url"], "title": item.get("title") or ""})
        return "".join(parts), sources


def _dedupe(sources):
    seen, out = set(), []
    for s in sources:
        if s["url"] not in seen:
            seen.add(s["url"])
            out.append(s)
    return out


def extract_json(text):
    """Return the first complete JSON object found in text, or raise LLMError."""
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    raise LLMError("The AI provider returned an unreadable result. Try again.")
