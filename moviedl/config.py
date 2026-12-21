"""Settings, paths and LLM provider presets."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from platformdirs import user_data_dir, user_downloads_dir

DATA_DIR = Path(os.environ.get("MOVIEDL_HOME") or user_data_dir("moviedl", appauthor=False))
RECIPES_DIR = DATA_DIR / "recipes"
SETTINGS_FILE = DATA_DIR / "settings.json"


# Every provider below except "anthropic" speaks the OpenAI-compatible
# /chat/completions protocol, which is what nearly every hosted and local
# (open-source) model server exposes. Leave `model` blank where we cannot
# know what the user has pulled/subscribed to.
PROVIDER_PRESETS: dict[str, dict] = {
    "anthropic": {"label": "Anthropic (Claude)", "protocol": "anthropic", "base_url": "", "model": "claude-opus-5-5", "needs_key": True},
    "openai": {"label": "OpenAI", "protocol": "openai", "base_url": "https://api.openai.com/v1", "model": "", "needs_key": True},
    "openrouter": {"label": "OpenRouter (any model)", "protocol": "openai", "base_url": "https://openrouter.ai/api/v1", "model": "", "needs_key": True},
    "gemini": {"label": "Google Gemini", "protocol": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "", "needs_key": True},
    "groq": {"label": "Groq", "protocol": "openai", "base_url": "https://api.groq.com/openai/v1", "model": "", "needs_key": True},
    "deepseek": {"label": "DeepSeek", "protocol": "openai", "base_url": "https://api.deepseek.com/v1", "model": "", "needs_key": True},
    "together": {"label": "Together AI", "protocol": "openai", "base_url": "https://api.together.xyz/v1", "model": "", "needs_key": True},
    "ollama": {"label": "Ollama (local, open-source)", "protocol": "openai", "base_url": "http://localhost:11434/v1", "model": "", "needs_key": False},
    "lmstudio": {"label": "LM Studio (local)", "protocol": "openai", "base_url": "http://localhost:1234/v1", "model": "", "needs_key": False},
    "vllm": {"label": "vLLM / llama.cpp / other OpenAI-compatible", "protocol": "openai", "base_url": "http://localhost:8000/v1", "model": "", "needs_key": False},
}


@dataclass
class Settings:
    provider: str = "anthropic"
    model: str = "claude-opus-5-5"
    api_key: str = ""
    base_url: str = ""
    # "native": provider's tool-calling API. "json": tools described in the
    # prompt and parsed from the reply - for models without tool support.
    tool_mode: str = "native"
    vision: bool = True  # send screenshots to the model (needs a vision model)
    effort: str = "high"  # Anthropic only; "" to omit
    max_agent_steps: int = 60
    download_dir: str = field(default_factory=lambda: str(Path(user_downloads_dir()) / "MovieDL"))
    headless: bool = True  # False = show the browser window while it works
    browser_channel: str = ""  # "", "chrome" or "msedge" to use an installed browser
    quality_preference: str = "highest available quality"
    catalog: list[str] = field(default_factory=lambda: ["https://thenkiri.com/"])
    max_parallel_jobs: int = 2

    @property
    def protocol(self) -> str:
        return PROVIDER_PRESETS.get(self.provider, {}).get("protocol", "openai")

    def resolved_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        env = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY",
               "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "deepseek": "DEEPSEEK_API_KEY",
               "together": "TOGETHER_API_KEY"}.get(self.provider)
        return os.environ.get(env, "") if env else ""

    def resolved_base_url(self) -> str:
        return (self.base_url or PROVIDER_PRESETS.get(self.provider, {}).get("base_url", "")).rstrip("/")

    def llm_problem(self) -> str | None:
        """Why the AI can't be used right now (None = ready)."""
        preset = PROVIDER_PRESETS.get(self.provider)
        if not preset:
            return f"provider {self.provider!r} isn't set up"
        if not self.model and preset["protocol"] != "anthropic":
            return "no model name is set"
        if preset["protocol"] != "anthropic" and not self.resolved_base_url():
            return "no base URL is set"
        if preset["needs_key"] and not self.resolved_api_key():
            return f"no API key is set for {preset['label']}"
        return None

    def public(self) -> dict:
        d = asdict(self)
        key = self.resolved_api_key()
        d["api_key"] = ""
        d["has_key"] = bool(key)
        d["key_hint"] = ("…" + key[-4:]) if len(key) > 8 else ""
        d["llm_problem"] = self.llm_problem()
        return d


def load_settings() -> Settings:
    s = Settings()
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text("utf-8"))
            names = {f.name for f in fields(Settings)}
            for k, v in raw.items():
                if k in names:
                    setattr(s, k, v)
        except (OSError, ValueError):
            pass
    return s


def save_settings(s: Settings) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(asdict(s), indent=2), "utf-8")
    try:
        os.chmod(SETTINGS_FILE, 0o600)  # contains the API key
    except OSError:
        pass


def update_settings(s: Settings, patch: dict) -> Settings:
    names = {f.name for f in fields(Settings)}
    for k, v in patch.items():
        if k not in names:
            continue
        if k == "api_key" and not v:
            continue  # blank means "keep existing"
        setattr(s, k, v)
    if "provider" in patch and patch["provider"] in PROVIDER_PRESETS and "model" not in patch:
        s.model = PROVIDER_PRESETS[patch["provider"]]["model"]
    return s
