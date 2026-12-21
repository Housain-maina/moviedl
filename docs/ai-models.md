# AI models

MovieDL works with any LLM. The model is used for one thing only: **learning a site** the first
time, or re-learning it after the site changes. Once a site has a recipe, downloads from it make no
AI calls at all, so the choice of model affects how well and how quickly sites are learned, not how
downloads run.

## Supported providers

| Provider (in Settings) | Protocol | Base URL (pre-filled) | Key | Notes |
|---|---|---|---|---|
| **Anthropic (Claude)** | Anthropic SDK | - | yes | Default model `claude-opus-5-5`. Supports screenshots. |
| **DeepSeek** | OpenAI-compatible | `https://api.deepseek.com/v1` | yes | Tested: `deepseek-v4-pro` learned thenkiri.com, films and series, first try. |
| OpenAI | OpenAI-compatible | `https://api.openai.com/v1` | yes | |
| OpenRouter | OpenAI-compatible | `https://openrouter.ai/api/v1` | yes | Access to many hosted models with one key. |
| Google Gemini | OpenAI-compatible | `https://generativelanguage.googleapis.com/v1beta/openai` | yes | |
| Groq | OpenAI-compatible | `https://api.groq.com/openai/v1` | yes | |
| Together AI | OpenAI-compatible | `https://api.together.xyz/v1` | yes | |
| **Ollama** (local, open-source) | OpenAI-compatible | `http://localhost:11434/v1` | no | Free, runs on your machine. |
| LM Studio (local) | OpenAI-compatible | `http://localhost:1234/v1` | no | |
| vLLM / llama.cpp / other | OpenAI-compatible | `http://localhost:8000/v1` | no | Any server exposing `/chat/completions`. |

Any other OpenAI-compatible service works too: pick *vLLM / llama.cpp / other* and change the base
URL.

## Settings that matter

| Setting | What to choose |
|---|---|
| **Model** | The exact model ID your provider uses. To list them, call the provider's `/models` endpoint or check its dashboard. |
| **Tool mode** | `native tool calling` for most models. Choose `JSON in text` only if your model doesn't support tools; the server will usually return an error mentioning "tool". |
| **Send screenshots** | On only for models that can read images (Claude, `deepseek-flash`, GPT-4-class vision models, Gemini). Leave it off otherwise. |
| **Effort** | Claude only: how hard it thinks. `high` is a good default for learning sites. |
| **Max agent steps** | Upper limit on actions per learning run (default 60). Simple sites take 5–15. |

## Recommended setups

### DeepSeek (cheap, strong)

| Setting | Value |
|---|---|
| Provider | DeepSeek |
| Model | `deepseek-v4-pro` (stronger) or `deepseek-flash` (faster, can read screenshots) |
| Tool mode | native |
| Send screenshots | off for `deepseek-v4-pro`, on for `deepseek-flash` |

Measured on thenkiri.com with `deepseek-v4-pro`:

| Task | AI calls | Tokens | Time |
|---|---|---|---|
| Learn the site from scratch (search + film download) | 6 | 61.8k in / 5.1k out | 110 s |
| Learn the series part of an existing recipe | 5 | 37.8k in / 2.1k out | 73 s |
| Any later download | 0 | 0 | 13–22 s |

### Claude

| Setting | Value |
|---|---|
| Provider | Anthropic (Claude) |
| Model | `claude-opus-5-5` |
| Effort | high |
| Send screenshots | on |

The API key can also come from the `ANTHROPIC_API_KEY` environment variable. MovieDL enables
Anthropic's server-side refusal fallback for current Claude models; see
[Development](development.md#llm-layer).

### Local, open-source (Ollama)

1. Install [Ollama](https://ollama.com) and pull a model with good **tool-calling** support, for
   example a recent Qwen or Llama instruct model: `ollama pull <model>`.
2. Settings: Provider *Ollama*, Model = the name you pulled, no key.
3. If the model replies with plain text instead of using tools, switch **Tool mode** to
   `JSON in text`.
4. Leave **Send screenshots** off unless it is a vision model.

Smaller local models may need several attempts to learn a site, or may fail on complex sites.
Because learning happens once per site, a reasonable approach is to learn sites with a stronger
hosted model and then use them offline forever.

## Environment variables for keys

If the API key field in Settings is empty, MovieDL reads these:

| Provider | Variable |
|---|---|
| Anthropic | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| Gemini | `GEMINI_API_KEY` |
| Groq | `GROQ_API_KEY` |
| DeepSeek | `DEEPSEEK_API_KEY` |
| Together | `TOGETHER_API_KEY` |

## Privacy

While learning, MovieDL sends the AI provider the site's page text, a list of the page's links and
buttons, and (if enabled) screenshots. It never sends your files, other browsing, or anything
from your computer. Replaying recipes sends nothing to any AI provider. With a local model
(Ollama, LM Studio), nothing leaves your machine at all.

## Switching models later

Recipes don't depend on the model that wrote them. You can learn with one model, switch to another,
and every existing recipe keeps working. The Recipes tab shows which model learned each site.
