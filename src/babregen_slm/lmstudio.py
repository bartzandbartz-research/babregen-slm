"""Loopback-only LM Studio client for the local SLM Coach.

Follows babregen's confinement contract:
- Refuses any non-loopback endpoint (only localhost, 127.0.0.1, ::1).
- Uses stdlib http.client directly (no proxies, no redirects).
- Never uses response_format=json_schema (avoids LM Studio reasoning-model bug
  documented in full-workflow-terminal.qmd lines 1534-1537).
- Whether the model may be asked at all is decided by the caller, who knows whether a
  step of the study runs (`babregen_slm.coach.Situation.busy`).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

EXCERPT_MARK = "[Excerpt "
"""The start of the line that names an excerpt of the documentation in a prompt of the
coach. The mock model lists these lines, so that the path of the excerpts can be seen
without a model."""

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

DEFAULT_CONTEXT_LENGTH = 65536
"""The context length that a new study is proposed with, in tokens. The request and the
reply of the model share it. The setup page shows it before the freeze, and the person
accepts it or enters another value."""

EARLIER_CONTEXT_LENGTH = 32768
"""The context length of the studies before babregen 3.0, which the setup page offers by
name."""


def load_command(model: str, context_length: int) -> str:
    """The command of LM Studio that loads `model` alone with `context_length`."""
    return f"lms load {model} --context-length {context_length} --parallel 1"


class NonLocalEndpointError(ValueError):
    """Raised when an endpoint is not strictly local loopback."""


MODEL_GLOB = ".lmstudio/models/*/*/*.gguf"
"""Where LM Studio keeps the files of its models, below the home directory."""

PROJECTOR = "mmproj-"
"""The start of the name of a projector file, which sits beside a vision model."""


def model_files(home: Path | None = None) -> tuple[Path, ...]:
    """The model files that LM Studio holds on this machine, by name. The directory is
    listed and no file is opened. A file whose name starts with ``mmproj-`` is the
    projector of a vision model and no model, so it is never listed.

    Args:
        home: The home directory; that of the user if left out.
    """
    try:
        found = (home or Path.home()).glob(MODEL_GLOB)
        return tuple(sorted(p for p in found if not p.name.startswith(PROJECTOR)))
    except OSError:
        return ()


def file_sha256(path: Path) -> str:
    """The SHA-256 of a file as 64 hexadecimal digits, read in pieces: a model file has
    many gigabytes."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for piece in iter(lambda: stream.read(1 << 20), b""):
            digest.update(piece)
    return digest.hexdigest()


class LmStudioError(RuntimeError):
    """Raised when LM Studio is unreachable or returns an invalid reply."""


class NoLoadedList(LmStudioError):
    """Raised when the server answers but has no list of loaded models: another server
    than LM Studio, which can say which models it offers but not what is loaded."""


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
    try:
        port = parsed.port or 1234
    except ValueError as exc:
        raise NonLocalEndpointError(
            f"The endpoint {endpoint!r} has no valid port"
        ) from exc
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

    def list_models(self) -> list[str]:
        """Query GET /v1/models on localhost and return loaded model identifiers."""
        if self.mock:
            return ["qwen4-35b-a3b"]
        conn = http.client.HTTPConnection(
            self.host, self.port, timeout=min(self.timeout, 10.0)
        )
        try:
            conn.request("GET", f"{self.base_path}/v1/models")
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status != 200:
                raise LmStudioError(
                    f"GET /v1/models returned HTTP {resp.status}: {raw[:200]}"
                )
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

    def loaded_models(self) -> list[tuple[str, int]]:
        """Query GET /api/v0/models on localhost: the language models that are loaded,
        each with the context length it was loaded with. No prompt is sent."""
        if self.mock:
            return [("qwen4-35b-a3b", DEFAULT_CONTEXT_LENGTH)]
        conn = http.client.HTTPConnection(
            self.host, self.port, timeout=min(self.timeout, 10.0)
        )
        try:
            conn.request("GET", f"{self.base_path}/api/v0/models")
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status == 404:
                raise NoLoadedList(
                    f"the model server at {self.endpoint} has no list of loaded models"
                )
            if resp.status != 200:
                raise LmStudioError(
                    f"GET /api/v0/models returned HTTP {resp.status}: {raw[:200]}"
                )
            found = []
            for item in json.loads(raw).get("data", []):
                length = item.get("loaded_context_length")
                if (
                    item.get("state") == "loaded"
                    and item.get("type") in ("llm", "vlm")
                    and isinstance(length, int)
                    and not isinstance(length, bool)
                    and length > 0
                ):
                    found.append((str(item["id"]), length))
            return found
        except OSError as exc:
            raise LmStudioError(
                f"Cannot reach local LM Studio server at {self.endpoint}: {exc}"
            ) from exc
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LmStudioError(
                f"Unexpected /api/v0/models JSON payload: {exc}"
            ) from exc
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
        if self.mock:
            snippet = user.strip().splitlines()[0][:120] if user.strip() else ""
            given = [ln for ln in user.splitlines() if ln.startswith(EXCERPT_MARK)]
            told = "".join(f"\n  {ln}" for ln in given) or " none"
            return ChatReply(
                content=(
                    f"[Mock Local SLM ({model})] A fixed text: no model server was asked.\n"
                    f"- The request began: {snippet}\n"
                    f"- Excerpts of the documentation in the prompt:{told}\n"
                    "- The checks of babregen decide; this text explains and starts nothing."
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
