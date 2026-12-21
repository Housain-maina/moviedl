# Getting started

This page takes you from nothing to a first download in about ten minutes.

## 1. Requirements

- **Python 3.10 or newer** (3.12 recommended), unless you use a pre-built app.
- About **400 MB** of free disk space for the app and its browser engine.
- An **AI model**, used only to learn new sites. See [AI models](ai-models.md). A free local model
  through Ollama works; so does a paid API such as Claude or DeepSeek.
- Optional: **ffmpeg** on your PATH, needed only for sites that stream video as HLS/DASH instead of
  offering a file.

## 2. Install

### From source (Windows, macOS, Linux)

```bash
git clone <this repository> movie-downloader
cd movie-downloader
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e .
```

On **Linux**, also install the native-window backend, or the app opens in your web browser instead:

```bash
pip install -e ".[qt]"
```

Then download the browser engine (one time, about 150 MB):

```bash
moviedl install-browser
```

### Pre-built app

If someone has built MovieDL for your OS (see [Development → Packaging](development.md#packaging)),
unzip it and run `MovieDL` (`MovieDL.exe` on Windows, `MovieDL.app` on macOS). The browser engine
downloads automatically on first launch.

## 3. Check your setup

```bash
moviedl doctor
```

Example output:

```
data dir      : /home/you/.local/share/moviedl
downloads     : /home/you/Downloads/MovieDL
LLM           : anthropic / claude-opus-5-5  tool_mode=native
                ⚠️  no API key (set it in Settings or ANTHROPIC_API_KEY)
ffmpeg        : /usr/bin/ffmpeg
browser       : OK (chromium 161.0.8219.4)
```

Fix anything marked ⚠️ or ❌ before continuing; [Troubleshooting](troubleshooting.md) covers each one.

## 4. Open the app and choose an AI model

```bash
moviedl          # desktop window
# or
moviedl serve    # web app at http://127.0.0.1:8765
```

Go to **Settings → AI model**:

1. Choose a **Provider**, e.g. *DeepSeek*, *Anthropic (Claude)* or *Ollama (local)*.
2. Enter a **Model**, e.g. `deepseek-v4-pro` or `claude-opus-5-5`. For Ollama, use the name of a
   model you have pulled.
3. Paste your **API key**. Local models don't need one.
4. Turn off **Send screenshots** unless the model can read images.
5. Click **Save**.

[AI models](ai-models.md) has recommended settings for each provider.

## 5. Add a site

Go to **Sites**, paste a site's address (for example `https://thenkiri.com/`) and click **Add site**.
Sites are tried in order when you search by name.

## 6. Download something

On the **Download** tab, type a title and click **Get it**:

- A film: `The Cat in the Hat 2026`
- A series episode: `Sacred Jewel S01E03`
- A series, letting the app ask you: `Sacred Jewel`
- Or paste a link to a film's page.

The first time, the job shows **LEARNING** while the AI explores the site (usually one to three
minutes). Click **Log** to watch what it does. Later downloads from that site skip this step and
start in seconds.

Files are saved to your download folder: `~/Downloads/MovieDL` unless you change it in Settings.

## Next steps

- [User guide](user-guide.md): series, the catalogue, editing recipes, the terminal commands.
- [AI models](ai-models.md): choosing a model, costs, and local models.
