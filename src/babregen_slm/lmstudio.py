"""Loopback-only LM Studio client for the local SLM Coach.

Follows babregen's confinement contract:
- Refuses any non-loopback endpoint (only localhost, 127.0.0.1, ::1).
- Uses stdlib http.client directly (no proxies, no redirects, zero runtime deps).
- Never uses response_format=json_schema (avoids LM Studio reasoning-model bug
  documented in full-workflow-terminal.qmd lines 1534-1537).
- Supports a concurrency lock (`busy`) so the Coach never competes with an active
  `babregen local` (--parallel 1) run.
"""

from __future__ import annotations

import http.client
import json
import threading
import urllib.parse
from dataclasses import dataclass

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class NonLocalEndpointError(ValueError):
    """Raised when an endpoint is not strictly local loopback."""


class LmStudioError(RuntimeError):
    """Raised when LM Studio is unreachable or returns an invalid reply."""


def validate_local_endpoint(endpoint: str) -> tuple[str, int, str]:
    """Validate that `endpoint` is http://<loopback>[:port] and return (host, port, base_path)."""
    parsed = urllib.parse.urlparse(endpoint.strip())
    if parsed.scheme != "http":
        raise NonLocalEndpointError(
            f"Only local http:// endpoints are allowed, got scheme '{parsed.scheme}'"
        )
    host = (parsed.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise NonLocalEndpointError(
            f"Refused non-loopback endpoint host '{host}'. "
            f"Allowed hosts: {', '.join(sorted(LOCAL_HOSTS))}"
        )
    port = parsed.port or 1234
    base_path = parsed.path.rstrip("/")
    return host, port, base_path


@dataclass(frozen=True)
class ChatReply:
    content: str
    model: str
    source: str  # "lmstudio" | "mock" | "fallback"
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LmStudioClient:
    """Minimal loopback-only client for LM Studio's OpenAI-compatible HTTP server."""

    def __init__(
        self,
        endpoint: str = "http://127.0.0.1:1234",
        *,
        timeout: float = 120.0,
        mock: bool = False,
    ) -> None:
        self.host, self.port, self.base_path = validate_local_endpoint(endpoint)
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        self.mock = mock
        self._busy_lock = threading.Lock()
        self._generator_active = False

    def set_generator_active(self, active: bool) -> None:
        """Mark whether babregen local (--parallel 1) is actively using LM Studio."""
        with self._busy_lock:
            self._generator_active = active

    @property
    def generator_active(self) -> bool:
        with self._busy_lock:
            return self._generator_active

    def list_models(self) -> list[str]:
        """Query GET /v1/models on localhost and return loaded model identifiers."""
        if self.mock:
            return ["qwen4-35b-a3b"]
        conn = http.client.HTTPConnection(self.host, self.port, timeout=min(self.timeout, 10.0))
        try:
            conn.request("GET", f"{self.base_path}/v1/models")
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status != 200:
                raise LmStudioError(f"GET /v1/models returned HTTP {resp.status}: {raw[:200]}")
            data = json.loads(raw)
            return [str(item["id"]) for item in data.get("data", []) if "id" in item]
        except OSError as exc:
            raise LmStudioError(
                f"Cannot reach local LM Studio server at {self.endpoint}: {exc}"
            ) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise LmStudioError(f"Unexpected /v1/models JSON payload: {exc}") from exc
        finally:
            conn.close()

    def chat(
        self,
        model: str,
        system: str,
        user: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 768,
    ) -> ChatReply:
        """Send a bounded stateless chat completion request to LM Studio."""
        if self.generator_active:
            raise LmStudioError(
                "LM Studio is currently reserved for an active babregen run (--parallel 1). "
                "Using deterministic fallback while the run completes."
            )
        if self.mock:
            snippet = user.strip().splitlines()[0][:120] if user.strip() else ""
            return ChatReply(
                content=(
                    f"[Mock Local SLM ({model})] Guidance based on your current study state:\n"
                    f"- Request received: {snippet}\n"
                    "- Deterministic checks remain authoritative; review the exact command "
                    "preview before approving any state-changing action."
                ),
                model=model,
                source="mock",
            )

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request(
                "POST",
                f"{self.base_path}/v1/chat/completions",
                body=body,
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status != 200:
                raise LmStudioError(
                    f"POST /v1/chat/completions returned HTTP {resp.status}: {raw[:300]}"
                )
            data = json.loads(raw)
            msg = data["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            if not content:
                raise LmStudioError("LM Studio returned an empty assistant message.")
            usage = data.get("usage", {})
            return ChatReply(
                content=content,
                model=str(data.get("model", model)),
                source="lmstudio",
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
            )
        except OSError as exc:
            raise LmStudioError(
                f"Cannot reach local LM Studio server at {self.endpoint}: {exc}"
            ) from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LmStudioError(f"Malformed LM Studio response: {exc}") from exc
        finally:
            conn.close()
