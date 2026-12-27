<p align="center">
  <img src="docs/assets/logo.svg" width="112" alt="Dekhao logo">
</p>

<h1 align="center">Dekhao</h1>

<p align="center">
  <b>Tell your computer what to do. Watch it happen.</b><br>
  An open-source desktop agent that sees your screen, clicks, types, and draws on top of your apps.<br>
  Windows · macOS · Linux · any vision model
</p>

<p align="center">
  <a href="https://github.com/Srijond/Dekhao_AI/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Srijond/Dekhao_AI/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2346c9"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-2346c9">
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-ff3b6b"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-it-can-do">Features</a> ·
  <a href="#models">Models</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/SKYDIVE.md">Skydive feature map</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

---

Dekhao is a free, open-source take on the idea behind OpenAI's
[Skydive](https://openai.com/index/meet-skydive/): a layer over your desktop that
turns words into actions. Press a shortcut, say or type what you want, and
Dekhao looks at your screen and does it, while you watch, steer, or take the
mouse back at any moment.

Skydive runs only inside the ChatGPT Mac app on a paid plan. Dekhao runs on
Windows, macOS and Linux, and works with whichever model you choose:
OpenAI, Anthropic, Google Gemini, OpenRouter, or a model on your own machine
through Ollama or LM Studio.

> Dekhao (দেখাও, "show me") is built on [OpenSky](https://github.com/Abhishek764/opensky) by Abhishek and its
> contributors, under the MIT license. It adds macOS support, typed commands and workflows, one-window mode, and guides
> that show how your own program works.
>
> Dekhao is an independent project. It is not affiliated with,
> endorsed by, or connected to OpenAI.

## What it can do

| | |
| --- | --- |
| **Act in any app** | Clicks, double-clicks, drags, scrolls, types and presses shortcuts in whatever is on screen. |
| **Just talk** | Always listening: say what you want and it acts when you pause. Prefer typing? `dekhao run "..."` in a terminal. |
| **Knows the controls** | On Windows it reads the buttons, fields, links, tabs and menu items of the app in front through UI Automation and sends the model a numbered list with each screenshot. The model presses a control by its number instead of guessing pixels: 9 ms a press against about 60 ms for a mouse click (measured), and no near misses. Password fields are never read, and only the app in front is. |
| **Follow it by eye** | While it works, Dekhao's own blue cursor flies across the screen to each control it uses, also when it presses one without your mouse. It only shows what happens: no action waits for it. With reduced motion set in Windows it jumps instead. |
| **Show, don't just tell** | Ask "where's the mute button?" and it points at it. It can circle, box, arrow and label things on a transparent overlay, and show short on-screen captions. |
| **Knows your context** | Picks up the active window and any text you had selected when you summoned it. |
| **You stay in charge** | Press `Esc` twice, hit **Stop**, or press the shortcut again to stop. Use your mouse or keyboard and it pauses, then carries on once you stop. Talk while it works to change what it does. |
| **Reviews risky steps** | Sending, posting, paying, deleting and similar actions wait for your **Allow**, with a pointer on the spot a click would land while you decide. Pressing a control named Send, Delete, Pay, Submit and the like always asks, even when the model did not flag it. |
| **Fast loop** | Chains several actions per turn and gets a fresh screenshot automatically after each batch, so it never wastes a round trip asking to look. With an API key the reply streams in and each action runs as soon as the model has written it, while it writes the next. Screenshots go as JPEG: ready in 70 ms and about 140 KB on a 1080p screen, against 210 ms and 450 KB as PNG (measured). After acting it looks once the screen stops changing, so a menu or a new page is shown finished, not half drawn, and a launched app is seen as soon as its window settles: 0.66 s after the launch instead of a fixed 1.46 s (measured, Notepad). |
| **Private by default** | Screenshots go only to the model provider you configure, or nowhere at all with a local model. Screenshots and sound are never stored, and the log (`~/.dekhao/logs`) leaves out what you say; set `DEKHAO_LOG_WORDS=1` to include it while debugging. |

Full comparison with Skydive: [docs/SKYDIVE.md](docs/SKYDIVE.md).

## Download

There is no ready-made download yet: run it from source (below). On Windows you can build an installer, on a Mac an
app; on Linux use `dekhao run`.

To build the Windows installer:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_engine.ps1   # the Python engine, as plain files
cd desktop; npm run make                                              # out\make\squirrel.windows\x64\DekhaoSetup.exe
```

## Quick start (from source)

You need Python 3.10 or newer.

```bash
git clone https://github.com/Srijond/Dekhao_AI.git
cd Dekhao_AI
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[voice]"

# pick a provider and set its key
dekhao init --provider openai
export OPENAI_API_KEY=sk-...          # Windows PowerShell: $env:OPENAI_API_KEY="sk-..."

dekhao doctor --ping                  # checks screen capture, input, key, model
```

Then start the desktop app on Windows or macOS with Node 22.18 or newer:

```bash
cd desktop
npm install
npm start
```

It uses the `.venv` above; set `DEKHAO_PYTHON` to use a different Python.
Dekhao's windows are hidden from screenshots; set `DEKHAO_SHOW_IN_CAPTURE=1`
when you want to capture them. On Linux, use `dekhao run` in a terminal.

To build a macOS app you can open from Finder, install the engine in
`~/.local/bin` from the repository root and then package the shell:

```bash
uv tool install --with 'dekhao[voice] @ .' .
cd desktop
npm ci
npm run package
```

Open `Dekhao.app` under `desktop/out`. In **System Settings → Privacy &
Security**, allow microphone access for spoken commands, screen recording so
Dekhao can see the screen, and accessibility access so it can click and type.

Try:

- *"Open the Wi-Fi settings."*
- *"Point to where I change the font size."*
- *"Reply to this email saying I'll be there at 3."* (it will ask before sending)
- *"Summarise what I selected and paste it into a new note."*

Prefer the terminal? `dekhao run "open example.com and scroll to the bottom"`.

### Typed in the bar, no model needed

| Type | What it does |
|---|---|
| `only TextEdit`, `use this window` | Dekhao sees and uses that one window, and what it opens; `whole screen` ends it. Lasts until you quit. macOS only. |
| `open youtube in chrome` | Opens a well-known site, or an address such as `example.com`, in the browser you name. |
| `show numbers`, then `click 2` | Numbers the buttons of the app in front for 30 seconds. A button such as Delete or Send asks first. |
| `learn workflow morning` | Every request that goes well becomes a step, until `save workflow` or `cancel workflow`. `undo last step` takes one out. |
| `morning` or `run workflow morning` | Plays the steps in turn and stops at the first that fails. Steps that are not quick commands go to the model. |
| `workflows`, `delete workflow morning` | Lists or deletes them. They are kept as plain text in `~/.dekhao/workflows.json`: put no password in a step. |

### Guides: how your own program works, shown on its pages

Write down once how a program works, and ask "how does the stock module work, show me". Dekhao opens the pages in
order, draws a box around the fields and says what goes in them. A guide is a text file in `~/.dekhao/guides/`:

```
name: Stock module
match: stock, warehouse transfer
site: http://127.0.0.1:8000
pages: /stock/
app: Google Chrome
---
1. Item: /stock/item/add/
   - Item Name (required) ...
```

- It is sent to your model provider only with a request that has one of the `match` words, and so are screenshots of
  the pages it shows. Put no password or secret in it.
- While a guide is shown, typing, saving, adding rows and deleting are refused by Dekhao itself, whatever the model
  decides, and only addresses under `site` that start with one of `pages` open.
- `app` is the browser you are signed in with; leave it out for the default one.

On a Mac, Dekhao asks the browser in front to list what is on its pages, as a screen reader does. The browser then uses
a little more memory until it is restarted.

### The desktop app

`desktop/` is the Electron shell (bar, overlay, settings, tray)
that drives the Python agent through `dekhao engine`, a JSON-lines process on
stdin and stdout.

Say what you want or type it: click the bar, or open it from the tray, write the
task and press Enter. With *Listen for spoken commands* turned off in Settings the
shortcut opens the bar ready to type. With it on, Dekhao is always listening: say what you want ("open my downloads") and Dekhao acts on it
as soon as you pause. While it
works, anything you say changes the task under way, so it can start on the
first step while you are still explaining the rest. When it asks before a risky
step, say "yes" or "no" ("no, send it to Alex" works too). The mic button turns
the microphone off and on. In a room where other people talk, turn on *Only
start a task when I say "Dekhao" or "Sky" first* in Settings, and Dekhao then ignores
sentences that don't start with either ("Dekhao, open my downloads"). A small dot at the top middle of the screen is always there: blue while
Dekhao listens (it swells as you speak), amber while it works, grey when the
microphone is off. Click it to open the bar, or press **Ctrl+Alt+Space** (**Cmd+Shift+Space** on a Mac) to
have it take your next sentence. Dekhao keeps running in the tray until you say "Quit Dekhao" (or
"Dekhao, quit") or choose **Quit Dekhao** in the tray menu. If the microphone
is unplugged, the PC sleeps, or no microphone is free at start-up, Dekhao keeps
trying and starts listening again by itself; it stays off only when you mute it. If the bar or the pointer overlay crashes, or is closed with Alt+F4, it
comes straight back. An installed Dekhao starts with Windows; switch that off
with **Start with Windows** in the tray menu.

Everyday commands skip the model and happen at once: "make it bigger", "zoom
out", "scroll down", "go back", "new tab", "close the tab", "copy", "paste",
"undo", "save", "press enter", "volume up", "show the desktop", "minimize",
"find", "search this page", "print" (opens the print dialog), "full screen",
"address bar", "bold", "italic", "underline", and "write ..." or "type ..." to
type words where the cursor is ("write who are you"). Within 15 seconds of a scroll, zoom, volume or
tab command, "again", "more" or "keep going" repeats it and "a little more"
scrolls half as far. On Windows, a request that names one control on screen, such as
"click Save", "open the File menu" or "go to the Inbox tab", presses that
control directly: 80 to 150 ms from the request to the press (measured on
Notepad). If no control or more than one has that name, or the name says it
sends, pays or deletes, the model handles it. "Open Chrome" and other apps work the same way. Anything else goes to
the model, which takes about 4 to 5 seconds a step on the ChatGPT plan. When
the model knows its actions finish the job (a shortcut, an app, some typing) it
says so in the same reply, and Dekhao stops there instead of spending another
step to look at the result; a failed action is still checked; that is
the service's own response time (measured: the same with a smaller screenshot
or with GPT-5.6 Luna). Speech is turned into text on your PC with NVIDIA's
Parakeet TDT 0.6B v3, no key needed: about 0.1 s for a short command against
0.55 s for Whisper `base.en` (median of 8 clips, measured on a laptop CPU).
Transcribing starts as soon as you pause, so the
text is ready within about 0.1 s of the end of your sentence (measured on five
spoken commands; 0.55 s without the early start). If you carry on talking, the
early text is dropped and the whole sentence is transcribed again.
"Open Chrome," "Open Safari," and similar commands skip the model when Dekhao
finds the named app in the Windows Start menu or registry, or in a standard
macOS Applications folder. How soon the app appears depends on its startup time.

### Platform notes

- **macOS:** allow your terminal (or Python) under *System Settings → Privacy & Security* for **Screen Recording** and **Accessibility**, then restart it. `dekhao doctor` says which one is missing.
  Dekhao reads the controls of the app in front through Accessibility, as it does through UI Automation on Windows. Web pages in some browsers list few controls; there it works from the screenshot.
  Everyday commands use Mac shortcuts (Cmd+C, Cmd+[ and so on).
- **Linux:** an X11 session works out of the box. On Wayland, screen capture and input injection depend on your compositor; run an X11 session or XWayland apps.
- **Windows:** Dekhao's own windows are hidden from its screenshots automatically, so the model never sees them.

## Models

Dekhao talks to every provider through the OpenAI-compatible Chat Completions
API, so any model with **vision and tool calling** works.

| Provider | `dekhao init --provider` | Key variable | Notes |
| --- | --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY` | default model `gpt-4.1` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | default `claude-sonnet-5-5` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | default `gemini-2.5-flash` |
| xAI Grok | `xai` | `XAI_API_KEY` | default `grok-4` |
| Groq | `groq` | `GROQ_API_KEY` | fast Llama 4 vision models |
| Mistral | `mistral` | `MISTRAL_API_KEY` | default `mistral-medium-latest` |
| Together AI | `together` | `TOGETHER_API_KEY` | open-weight vision models |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | hundreds of models behind one key |
| Fireworks AI | `fireworks` | `FIREWORKS_API_KEY` | default Llama 4 Maverick |
| DeepInfra | `deepinfra` | `DEEPINFRA_API_KEY` | default Llama 4 Maverick |
| GitHub Models | `github` | `GITHUB_TOKEN` | default `openai/gpt-4.1` |
| NVIDIA (NIM) | `nvidia` | `NVIDIA_API_KEY` | default `nvidia/nemotron-3.5-super-vl-120b-a12b`; free credits at build.nvidia.com |
| Ollama | `ollama` | none | local; default `qwen3-vl:8b-instruct`. Pick one that lists both *vision* and *tools* |
| LM Studio | `lmstudio` | none | local |

In the app, open **Settings** (the ⚙ button or the tray icon), pick a
provider, paste your key and press **Fetch models** to choose from the models
your key can use. Keys are stored in your OS keychain.

### Use a plan you already have, no API key

Dekhao can also think through a vendor's own command-line tool, signed in
with your account, so there is no API key to fund:

| Plan | `dekhao init --provider` | Install and sign in once | Notes |
| --- | --- | --- | --- |
| ChatGPT (Plus, Pro, Business) | `chatgpt` | `npm i -g @openai/codex`, then `codex login` | tested; the first step about 10 s, then 2 to 6 s |
| OpenCode | `opencode` | `npm i -g opencode-ai`, then `opencode auth login` | uses the models you set up in OpenCode; pick one with `--model` |
| Google account | `gemini-cli` | `npm i -g @google/gemini-cli`, then run `gemini` once | Gemini CLI's free tier |

Dekhao keeps one `codex app-server` running for the ChatGPT plan, so each step
is a turn on a conversation Codex already holds and only the newest screenshot
and results are sent. Measured on one task: 11 s a step with a fresh `codex exec`
each time, 2 to 6 s a step on the warm server after a first step of about 10 s.
The server starts without your Codex MCP servers, plugins and skill list, which
halves the prompt Codex sends at the start of each conversation (9,800 tokens
against 18,800). Each action runs as soon as the model has written it, about
0.6 s before the reply ends.
OpenCode and the Gemini CLI still start once per step, so they take longer. For
the fastest steps use an API key with a fast vision model (Gemini Flash, Groq).

Claude Pro and Max can't be used this way: Anthropic doesn't allow other apps
to sign in with a claude.ai account. Use an Anthropic API key, or Claude
models through OpenRouter. To try Dekhao for free, use a Google AI Studio
key (Gemini has a free tier), a local model through Ollama, or the Gemini CLI.

Any other OpenAI-compatible server works as a custom provider: give it a name,
an endpoint and a model:

```
dekhao init --provider acme --base-url https://api.acme.example/v1 --model acme-v1
export DEKHAO_API_KEY=...
```

`DEKHAO_API_KEY`, `DEKHAO_PROVIDER`, `DEKHAO_MODEL` and `DEKHAO_BASE_URL`
override the config file. A custom provider can also keep its key in your OS
credential store (enter it in Settings and save). The Settings screen's
**Fetch models** works for custom providers too, using the endpoint you configured.

In Settings, **Add your own endpoint** is the same thing without a terminal:
pick it at the bottom of the provider list, give it a name, paste the URL of
its `/v1` root and fetch its models. A saved custom provider stays in the list
so you can switch back to it later.

To hear the on-screen captions as well as read them, add the `speak` extra:
`pip install -e ".[voice,speak]"`. A natural English voice
([Pocket TTS](https://github.com/kyutai-labs/pocket-tts)) runs on your PC's CPU. The
extra brings PyTorch, close to 1 GB, and the voice is a 220 MB download on first use.
Dekhao doesn't listen while it talks, so it never acts on its own voice; press the
shortcut to cut it off.

Voice runs on your PC when the `voice` extra is installed. The first start
fetches the Parakeet model once in the background (about 670 MB, from one
pinned revision, each file checked against its SHA-256) and uses Whisper
`base.en` until it is ready. Set `speech_model` to `"whisper"` to keep Whisper.
Without it, voice uses a speech-to-text endpoint (`/audio/transcriptions`).
OpenAI and Groq both offer one; set `stt_base_url`, `stt_api_key` and `stt_model` to use a
different provider from the main model.

## Configuration

`dekhao init` writes `~/.dekhao/config.json` (set `DEKHAO_HOME` to move it).
API keys are never written to this file; keep them in environment variables.

| Key | Default | What it does |
| --- | --- | --- |
| `hotkey` | `<ctrl>+<alt>+<space>`, on a Mac `<cmd>+<shift>+<space>` | Summon / stop shortcut ([pynput format](https://pynput.readthedocs.io/en/latest/keyboard.html#global-hotkeys)) |
| `mouse_speed` | `0` | Seconds your own pointer takes to reach a target. `0` is instant, and Dekhao's blue cursor shows where it goes; raise it to slow the clicks down. |
| `confirm_all_actions` | `false` | Review every action, not only sensitive ones. |
| `mouse_interrupt` | `true` | Pause while you use the mouse or keyboard, then carry on. |
| `grab_selection` | `true` | Read your selected text when summoned. |
| `voice` | `true` | Desktop app: listen for spoken tasks. Off: type them in the bar; the microphone stays closed and no speech model is fetched. |
| `wake_word` | `false` | Desktop app: with no task running, act only on sentences that start with "Dekhao" or "Sky". |
| `private_apps` | password managers | macOS: apps whose windows are blacked out in screenshots, and whose controls and selected text are never read. |
| `instructions` | `""` | Your own rules for every task, such as "answer in Hindi". |
| `speak_captions` | `true` | Say the captions at the bottom of the screen out loud, when the `speak` extra is installed. |
| `speaker_voice` | `alba` | The voice that speaks. Settings lists 19; click one to hear it. |
| `max_steps` | `30` | Model turns per task. |
| `screenshot_max_width` | `1280` | Screenshots are scaled to this width. |
| `grid` | `true` | Draw a faint coordinate grid on screenshots; improves click accuracy. Off with relative coordinates. |
| `coordinates` | `auto` | How the model gives positions: `pixels`, or `relative` (0 to 1000 across the screenshot, as Qwen3-VL does). `auto` goes by the model's name. |
| `keep_screenshots` | `2` | How many recent screenshots stay in the conversation. |
| `settle_seconds` | `1.5` | Most time to wait for the screen to stop changing after an action. |
| `speech_model` | `"parakeet"` | Speech to text on your PC: `"parakeet"`, or `"whisper"` for Whisper `base.en`. |

## How it works

```
 voice ──▶ engine ──────▶ Agent loop ────────────▶ model (any provider)
              ▲              │   ▲                        │
              │              │   └─ screenshot after ◀────┘ tool calls
     Stop / Esc Esc /        ▼        every batch
     mouse moved        ToolBox ─▶ Executor (mouse, keyboard, apps)
                           └────▶ Overlay  (pointer, shapes, captions)
```

The bar, overlay and settings are Electron windows; the agent, voice, screen
capture, input and hotkey run in Python behind `dekhao engine`.

The full design, including the threading model, coordinate mapping and the
safety layer, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Safety

Dekhao controls your real mouse and keyboard. Read this before you use it.

- It asks before actions it, or its rules, consider sensitive: sending, posting,
  buying, deleting, closing apps, running installers, destructive shell text.
  Set `confirm_all_actions` to review everything.
- A click is checked against the name of the control under it. On macOS, Enter is too: it asks when
  Enter would press a button such as Delete, or send in a chat app. Where an app does not name its
  controls, only the model's own flag asks.
- Slam the mouse into any screen corner to trigger an emergency stop.
- Text on screen is treated as data. The model is told to ignore instructions
  that appear on web pages or documents, but no prompt-injection defence is
  perfect: keep an eye on it on untrusted sites.
- It only opens `http`, `https` and `mailto` links, never other URL schemes.

Report security problems privately: see [SECURITY.md](SECURITY.md).

## Troubleshooting

Dekhao writes a rotating log to `~/.dekhao/logs/dekhao.log` (set `DEKHAO_HOME` to move it). The agent logs one line per model step showing where the step's time went, so you can tell whether a task is slow because of the model, the actions, or the screen settling:

```
step 1: model 4.80 s, actions 0.30 s, settle 0.35 s, screenshot 0.09 s
```

Set `DEKHAO_LOG_WORDS=1` to also log what was said (transcripts and answers) while debugging.

## Roadmap

- [ ] Streaming voice: start acting while you are still talking
- [ ] Continuous screen watching between actions
- [ ] Accessibility-tree grounding (UI Automation / AX / AT-SPI) next to pixels
- [ ] Multi-monitor support
- [ ] Signed installers for all three platforms
- [ ] Local speech-to-text

Want one of these? Pick it up: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributing

Bug reports, ideas and pull requests are all welcome, and good first issues
are labelled. Start with [CONTRIBUTING.md](CONTRIBUTING.md); please follow the
[Code of Conduct](CODE_OF_CONDUCT.md).

```bash
pip install -e ".[dev,voice]"
pytest
```

## Built on

[Electron](https://www.electronjs.org/) ·
[pyautogui](https://github.com/asweigart/pyautogui) ·
[mss](https://github.com/BoboTiG/python-mss) ·
[pynput](https://github.com/moses-palmer/pynput) ·
[keyring](https://github.com/jaraco/keyring)

## License

[MIT](LICENSE)
