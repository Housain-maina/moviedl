"""Provider-agnostic LLM layer.

The agent talks to a `Conversation`: send a user message and/or tool results,
get back a `Turn` (text + tool calls). Each adapter keeps the provider's own
native message history internally, so provider-specific details (Claude's
thinking blocks, OpenAI's tool_call ids, ...) are passed back untouched.

Adapters:
  * AnthropicConversation  - Claude via the official Anthropic SDK
  * OpenAIConversation     - any OpenAI-compatible /chat/completions server
                             (OpenAI, OpenRouter, Gemini, Groq, DeepSeek,
                             Ollama, LM Studio, vLLM, llama.cpp, ...)
                             with native tool calling OR a JSON-in-text
                             fallback for models that lack tool support.
"""
from __future__ import annotations

import json
import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import httpx

from .config import Settings


class LLMError(Exception):
    pass


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON schema (type: object)


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    image_b64: str | None = None  # JPEG screenshot
    is_error: bool = False


@dataclass
class Turn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: str = "end"  # end | tool | max_tokens | refusal
    usage: dict = field(default_factory=dict)


class Conversation(ABC):
    def __init__(self, settings: Settings, system: str, tools: list[ToolSpec]):
        self.settings = settings
        self.system = system
        self.tools = tools

    @abstractmethod
    async def send(self, user_text: str | None = None, tool_results: list[ToolResult] | None = None) -> Turn:
        ...

    async def aclose(self) -> None:
        pass


# --------------------------------------------------------------------------- Anthropic

# Claude models that accept the server-side refusal fallback ("default" form).
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2", "claude-sonnet-5-5")


class AnthropicConversation(Conversation):
    def __init__(self, settings: Settings, system: str, tools: list[ToolSpec]):
        super().__init__(settings, system, tools)
        import anthropic  # imported lazily so other providers don't need it configured

        self._anthropic = anthropic
        key = settings.resolved_api_key()
        kwargs = {"api_key": key} if key else {}
        if settings.base_url:
            kwargs["base_url"] = settings.base_url
        self.client = anthropic.AsyncAnthropic(max_retries=4, **kwargs)
        self.messages: list[dict] = []
        self.tool_defs = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]

    async def send(self, user_text=None, tool_results=None) -> Turn:
        content: list[dict] = []
        for r in tool_results or []:
            blocks: list[dict] = [{"type": "text", "text": r.content or "(empty)"}]
            if r.image_b64 and self.settings.vision:
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": r.image_b64}})
            content.append({"type": "tool_result", "tool_use_id": r.call_id, "content": blocks, "is_error": r.is_error})
        if user_text:
            content.append({"type": "text", "text": user_text})
        self.messages.append({"role": "user", "content": content})

        model = self.settings.model or "claude-opus-5-5"
        kwargs: dict = dict(
            model=model,
            max_tokens=16000,
            system=self.system,
            tools=self.tool_defs,
            messages=self.messages,
            cache_control={"type": "ephemeral"},  # history is append-only, so the prefix caches well
        )
        if self.settings.effort:
            kwargs["output_config"] = {"effort": self.settings.effort}
        betas = []
        if model in _FALLBACK_MODELS:
            betas.append("server-side-fallback-2026-07-01")
            kwargs["fallbacks"] = "default"
        a = self._anthropic
        try:
            if betas:
                resp = await self.client.beta.messages.create(betas=betas, **kwargs)
            else:
                resp = await self.client.beta.messages.create(**kwargs)
        except a.AuthenticationError as e:
            raise LLMError("Anthropic rejected the API key - set it in Settings.") from e
        except a.NotFoundError as e:
            raise LLMError(f"Model not found: {model}") from e
        except a.BadRequestError as e:
            raise LLMError(f"Bad request to Anthropic: {e.message}") from e
        except a.RateLimitError as e:
            raise LLMError("Rate limited by Anthropic; try again shortly.") from e
        except a.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError("Could not reach the Anthropic API.") from e

        # Append the full content (incl. thinking blocks) unchanged.
        self.messages.append({"role": "assistant", "content": resp.content})
        turn = Turn(usage={"in": resp.usage.input_tokens, "out": resp.usage.output_tokens})
        for b in resp.content:
            if b.type == "text":
                turn.text += b.text
            elif b.type == "tool_use":
                turn.tool_calls.append(ToolCall(b.id, b.name, dict(b.input or {})))
        if resp.stop_reason == "refusal":
            turn.stop = "refusal"
            if getattr(resp, "stop_details", None) and resp.stop_details.explanation:
                turn.text += f"\n[refusal: {resp.stop_details.explanation}]"
        elif resp.stop_reason == "max_tokens":
            turn.stop = "max_tokens"
        elif turn.tool_calls:
            turn.stop = "tool"
        return turn

    async def aclose(self):
        await self.client.close()


# --------------------------------------------------------------------------- OpenAI-compatible

JSON_PROTOCOL = """
## How to call tools
You cannot call functions natively. Instead, EVERY reply must be exactly one JSON object
(optionally inside a ```json code block) of the form:
{"thought": "<short reasoning>", "tool": "<tool name>", "args": { ... }}
Call exactly one tool per reply. You will receive the result in the next message.

## Available tools
"""


def _extract_json_object(text: str) -> dict | None:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [m.group(1)] if m else []
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            candidates.append(text[i:])
    for c in candidates:
        try:
            obj, _ = dec.raw_decode(c)
            if isinstance(obj, dict) and "tool" in obj:
                return obj
        except ValueError:
            continue
    return None


class OpenAIConversation(Conversation):
    def __init__(self, settings: Settings, system: str, tools: list[ToolSpec]):
        super().__init__(settings, system, tools)
        self.base_url = settings.resolved_base_url()
        if not self.base_url:
            raise LLMError("No base URL configured for the OpenAI-compatible provider.")
        if not settings.model:
            raise LLMError("No model name configured - set one in Settings (e.g. the model you pulled in Ollama).")
        self.json_mode = settings.tool_mode == "json"
        headers = {"Content-Type": "application/json"}
        key = settings.resolved_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        # Local models can be slow; be generous with read timeouts.
        self.http = httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(30.0, read=600.0))
        sys_text = system
        if self.json_mode:
            sys_text += "\n" + JSON_PROTOCOL + "\n".join(
                f"- {t.name}: {t.description}\n  args schema: {json.dumps(t.parameters)}" for t in tools
            )
        self.messages: list[dict] = [{"role": "system", "content": sys_text}]
        self.tool_defs = [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                          for t in tools]

    async def send(self, user_text=None, tool_results=None) -> Turn:
        images: list[str] = []
        if self.json_mode:
            parts = []
            for r in tool_results or []:
                parts.append(f"TOOL RESULT for {r.name}{' (ERROR)' if r.is_error else ''}:\n{r.content}")
                if r.image_b64:
                    images.append(r.image_b64)
            if user_text:
                parts.append(user_text)
            self._append_user("\n\n".join(parts), images)
        else:
            for r in tool_results or []:
                self.messages.append({"role": "tool", "tool_call_id": r.call_id, "content": r.content or "(empty)"})
                if r.image_b64:
                    images.append(r.image_b64)
            if images and self.settings.vision:
                # Most servers don't accept images inside tool messages; send them as a user turn.
                self._append_user(user_text or "Screenshot of the current page:", images)
            elif user_text:
                self._append_user(user_text, [])

        body: dict = {"model": self.settings.model, "messages": self.messages, "max_tokens": 8000}
        if not self.json_mode:
            body["tools"] = self.tool_defs
            body["tool_choice"] = "auto"
        try:
            r = await self.http.post(f"{self.base_url}/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Could not reach {self.base_url}: {e}") from e
        if r.status_code >= 400:
            hint = ""
            if r.status_code == 400 and "tool" in r.text.lower() and not self.json_mode:
                hint = " (this model may not support tool calling - switch Tool mode to 'json' in Settings)"
            raise LLMError(f"LLM server returned {r.status_code}: {r.text[:500]}{hint}")
        data = r.json()
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Unexpected response from LLM server: {str(data)[:500]}") from e

        usage = data.get("usage") or {}
        turn = Turn(text=msg.get("content") or "", usage={"in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens")})
        if choice.get("finish_reason") == "length":
            turn.stop = "max_tokens"

        if self.json_mode:
            self.messages.append({"role": "assistant", "content": turn.text})
            obj = _extract_json_object(turn.text)
            if obj:
                args = obj.get("args") or {}
                turn.tool_calls.append(ToolCall(uuid.uuid4().hex[:12], str(obj["tool"]), args if isinstance(args, dict) else {}))
        else:
            stored = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("reasoning_content"):  # DeepSeek & co. require it back during tool loops
                stored["reasoning_content"] = msg["reasoning_content"]
            if msg.get("tool_calls"):
                stored["tool_calls"] = msg["tool_calls"]
            self.messages.append(stored)
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {})
                raw = fn.get("arguments")
                if isinstance(raw, dict):
                    args = raw
                else:
                    try:
                        args = json.loads(raw or "{}")
                    except ValueError:
                        args = {"__invalid_json__": raw}
                turn.tool_calls.append(ToolCall(tc.get("id") or uuid.uuid4().hex[:12], fn.get("name", ""), args))
        if turn.tool_calls and turn.stop != "max_tokens":
            turn.stop = "tool"
        return turn

    def _append_user(self, text: str, images: list[str]):
        if images and self.settings.vision:
            content = [{"type": "text", "text": text}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images]
            self.messages.append({"role": "user", "content": content})
        else:
            self.messages.append({"role": "user", "content": text})

    async def aclose(self):
        await self.http.aclose()


def make_conversation(settings: Settings, system: str, tools: list[ToolSpec]) -> Conversation:
    if settings.protocol == "anthropic":
        return AnthropicConversation(settings, system, tools)
    return OpenAIConversation(settings, system, tools)
