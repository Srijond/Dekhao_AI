"""Dekhao's engine: the agent, screen, input and settings, driven over stdin/stdout.

The desktop shell (Electron) starts `dekhao engine` and talks to it in JSON lines.

Shell -> engine, one object per line: {"type": "<command>", "id"?: n, ...fields}
A command with an "id" gets {"type": "reply", "id": n, "ok": true, "result": ...}
or {"type": "reply", "id": n, "ok": false, "error": "..."}.

Engine -> shell events: ready, summon, toggle, status, tool, say, error, overlay,
working, confirm, finished, recording, transcript. Overlay coordinates are physical
screen pixels of the primary display.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from urllib.parse import urlparse
from typing import Any, Callable

from dekhao import __version__, secrets
from dekhao.bridges import BACKENDS
from dekhao.config import FREE_TIER_HINT, PRESETS, Config, load_config, save_config
from dekhao.logs import private
from dekhao.quick import STARTED, step_of
from dekhao.speech import VOICES, closing_caption

log = logging.getLogger("dekhao.engine")

Emit = Callable[[dict], None]
CONFIRM_TIMEOUT = 120
LOCAL_PROVIDERS = ("ollama", "lmstudio")

KEY_HELP = {
    "openai": "platform.openai.com/api-keys",
    "anthropic": "console.anthropic.com/settings/keys",
    "gemini": "aistudio.google.com/apikey  (free tier)",
    "openrouter": "openrouter.ai/keys",
    "xai": "console.x.ai",
    "groq": "console.groq.com/keys",
    "mistral": "console.mistral.ai/api-keys",
    "together": "api.together.ai/settings/api-keys",
    "fireworks": "fireworks.ai/api-keys",
    "deepinfra": "deepinfra.com/dashboard?tab=api-keys",
    "github": "github.com/settings/personal-access-tokens",
    "nvidia": "build.nvidia.com  (free credits)",
    "ollama": "No key: run `ollama serve`",
    "lmstudio": "No key: start the local server in LM Studio",
}
LABELS = {
    "openai": "OpenAI", "anthropic": "Anthropic (Claude)", "gemini": "Google Gemini", "xai": "xAI Grok",
    "groq": "Groq", "mistral": "Mistral", "together": "Together AI", "openrouter": "OpenRouter",
    "fireworks": "Fireworks AI", "deepinfra": "DeepInfra", "github": "GitHub Models",
    "nvidia": "NVIDIA (NIM)",
    "ollama": "Ollama (on this PC)", "lmstudio": "LM Studio (on this PC)",
}
def _base_url(value) -> str | None:
    """A provider endpoint: http(s) only, since the key is sent there."""
    url = str(value or "").strip()
    if not url:
        return None
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        raise ValueError("Base URL must start with http:// or https://")
    return url


MODIFIERS = {"<ctrl>", "<alt>", "<shift>", "<cmd>"}


def _hotkey(value) -> str:
    """A global shortcut in pynput form, such as <ctrl>+<alt>+o, with a modifier and a key."""
    from pynput import keyboard

    hotkey = str(value or "").strip().lower()
    parts = hotkey.split("+")
    if not (MODIFIERS & set(parts)) or not (set(parts) - MODIFIERS):
        raise ValueError("The shortcut needs a modifier (Ctrl, Alt, Shift or Win) and one other key")
    try:
        keyboard.HotKey.parse(hotkey)
    except ValueError:
        raise ValueError(f"Not a key combination: {value}") from None
    return hotkey


def _speed(value, default: float) -> float:
    try:
        return min(max(float(value), 0.0), 2.0)
    except (TypeError, ValueError):
        return default


MAX_INSTRUCTIONS = 4000
PROVIDER_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")  # also a keychain account name and a Settings label
MIC_STALL_SECONDS = 3.0  # an open microphone sends sound 20 times a second; this long without any, it is gone
KEYBOARD_SETTLES = 0.15  # seconds macOS and Windows take to hand the keyboard to the app behind the bar
AWAKE_SECONDS = 10  # after "Dekhao" or "Sky" alone, or the shortcut, the next sentence needs no wake word
WAKE = re.compile(r"^\s*(?:(?:hey|hi|ok|okay)[\s,]+)?(?:de\s*khao|দেখাও|open\s*sky|sky|skye|skai|skies)\b[\s,.!?:;-]*(.*)$", re.I | re.S)
YES = re.compile(r"^\s*(?:yes|yeah|yep|yup|allow|do it|go ahead|sure|okay|ok|confirm|approve)\b", re.I)
NO = re.compile(r"^\s*(?:no|nope|deny|don't|do not|stop|cancel|wait)\b", re.I)
# Closing Dekhao itself names it, so "quit" or "close the tab" never closes the app.
QUIT = re.compile(r"^\s*(?:(?:hey|hi|ok|okay)[\s,]+)?(?:"
                  r"(?:de\s*khao|দেখাও|open\s*sky|sky)[\s,]+(?:please\s+)?(?:quit|exit|shut\s+down|close\s+yourself|turn\s+off)"
                  r"|(?:please\s+)?(?:quit|exit|close|shut\s+down|turn\s+off)\s+(?:de\s*khao|দেখাও|open\s*sky)"
                  r")[\s.!]*$", re.I)


def _voice(value, current: str) -> str:
    if value not in (*VOICES, current):  # current: one set by hand in the config file
        raise ValueError(f"unknown voice {value!r}")
    return value


def _instructions(value) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_INSTRUCTIONS:
        raise ValueError(f"custom instructions are limited to {MAX_INSTRUCTIONS} characters")
    return text


SETTABLE = ("provider", "model", "base_url", "mouse_speed", "confirm_all_actions", "grab_selection", "voice", "wake_word",
            "instructions", "microphone", "speak_captions", "speaker_voice")


def providers(cfg: Config | None = None) -> list[dict]:
    """Every provider the settings screen offers, plans first.

    A provider the user configured themselves (any name, its own endpoint and
    model) is listed too, so Settings can select it. Settings also offers an
    empty "custom" row to type a new one into.
    """
    out = []
    for b in BACKENDS.values():
        out.append({"id": b.name, "label": b.label, "kind": "plan", "default_model": "",
                    "installed": b.path() is not None, "sign_in": b.sign_in, "has_key": False, "help": "",
                    "hint": "", "custom": False})
    for pid, (base, model, _) in sorted(PRESETS.items(), key=lambda kv: LABELS.get(kv[0], kv[0])):
        kind = "local" if pid in LOCAL_PROVIDERS else "api"
        out.append({"id": pid, "label": LABELS.get(pid, pid), "kind": kind, "default_model": model or "",
                    "base_url": base, "installed": True, "sign_in": "", "help": KEY_HELP.get(pid, ""),
                    "hint": FREE_TIER_HINT.get(pid, ""), "custom": False,
                    "has_key": bool(secrets.get_key(pid))})
    if cfg is not None and cfg.provider not in BACKENDS and cfg.provider not in PRESETS:
        out.append({"id": cfg.provider, "label": cfg.provider, "kind": "api", "default_model": cfg.model or "",
                    "base_url": cfg.base_url or "", "installed": True, "sign_in": "", "help": "",
                    "hint": "", "custom": True, "has_key": bool(secrets.get_key(cfg.provider))})
    return out


def is_ready(cfg: Config) -> bool:
    """True when the chosen provider can answer: a signed-in CLI, a local server, or a key."""
    if cfg.provider in BACKENDS:
        return BACKENDS[cfg.provider].path() is not None
    try:
        _, _, key = cfg.resolve()
    except ValueError:
        return False
    return key != "not-needed" or cfg.provider in LOCAL_PROVIDERS or bool(cfg.base_url)


@dataclass
class Job:
    stopped: threading.Event = field(default_factory=threading.Event)
    hold_until: float = 0.0
    asking_model: bool = False  # a step is with the model, which takes what the user says meanwhile


@dataclass
class Engine:
    cfg: Config
    emit: Emit
    make_agent: Callable[["Engine"], Any]  # builds an Agent wired to this engine
    save: Callable[[Config], Any] = save_config
    on_saved: Callable[[Config], Any] = lambda cfg: None  # e.g. re-register the hotkey
    quick: Callable[[str], str | None] = lambda text: None  # answers simple commands without the model
    on_done: Callable[[str], Any] = lambda step: None  # the user's request went well; `step` does it again
    modes: Callable[[], dict] = dict  # the picked window and the workflow being learned, for the bar
    confirm: Callable[[str], bool] = lambda description: False  # ask(), with the keyboard handed back afterwards
    at_work: Callable[[], Any] = nullcontext  # around a task: the user's app in front, and their input watched
    aside: threading.Event = field(default_factory=threading.Event)  # the shell's bar has let go of the keyboard
    aside_seconds: float = 0.0  # most time to wait for that; 0 without a shell that says so
    job: "Job | None" = None  # work of the engine's own, such as a workflow, while it runs
    recorder: Any = None  # voice.Recorder, or None when there is no microphone support
    wire_voice: Callable[["Engine"], Any] = lambda engine: None  # sets recorder and transcribe, when voice is turned on
    speaker: Any = None  # speech.Speaker, or None when the speak extra is not installed
    captions: list[str] = field(default_factory=list)  # spoken so far in this task
    transcribe: Callable[[bytes], str] | None = None
    recording: bool = False
    awake_until: float = 0.0  # until then a sentence needs no wake word
    asking: bool = False  # a review is waiting for Allow or Deny
    muted: bool = False  # the user turned the microphone off: keep it off
    mic_error: str | None = None  # why the microphone last failed to open, reported once
    early: tuple[int, Future] | None = None  # a transcript started at the speaker's last pause, and its version
    agent: Any = None
    running: bool = False
    context: dict = field(default_factory=dict)
    _listen_lock: threading.Lock = field(default_factory=threading.Lock)  # listen/stop never overlap
    _confirm: threading.Event = field(default_factory=threading.Event)
    _confirm_ok: bool = False

    # -- protocol --------------------------------------------------------------

    def handle_line(self, line: str) -> None:
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                raise ValueError("expected an object with a string 'type'")
        except (json.JSONDecodeError, ValueError) as e:
            self.emit({"type": "error", "text": f"Bad message: {e}"})
            return
        handler = COMMANDS.get(msg["type"])
        msg_id = msg.get("id")
        try:
            if handler is None:
                raise ValueError(f"unknown command {msg['type']!r}")
            result = handler(self, msg)
            if msg_id is not None:
                self.emit({"type": "reply", "id": msg_id, "ok": True, "result": result})
        except Exception as e:  # the shell shows it; the engine keeps running
            log.exception("command %s failed", msg.get("type"))
            if msg_id is not None:
                self.emit({"type": "reply", "id": msg_id, "ok": False, "error": str(e)})
            else:
                self.emit({"type": "error", "text": str(e)})

    def on_agent_event(self, kind: str, text: str) -> None:
        if self.job is not None and self.job.stopped.is_set():  # stopped just as this step's run began
            self.agent.stop()
        kinds = {"assistant": "say", "answer": None}
        kind = kinds.get(kind, kind)
        if kind:
            self.emit({"type": kind, "text": text})
        if kind == "say":
            self.speak(text)

    # -- commands ----------------------------------------------------------------

    def hello(self, _msg: dict) -> dict:
        return {"version": __version__, "ready": is_ready(self.cfg), "voice": self.recorder is not None,
                "listening": self.recording, "voice_on": self.cfg.voice, "modes": self.modes()}

    def get_settings(self, _msg: dict) -> dict:
        return {"config": {k: getattr(self.cfg, k) for k in SETTABLE}, "hotkey": self.cfg.hotkey,
                "providers": providers(self.cfg), "can_speak": self.speaker is not None, "voices": list(VOICES),
                "ready": is_ready(self.cfg)}

    def save_settings(self, msg: dict) -> dict:
        provider = msg.get("provider")
        if not isinstance(provider, str) or not PROVIDER_NAME.fullmatch(provider):
            raise ValueError(f"provider must be a short lowercase name, got {provider!r}")
        if provider == "stt":
            raise ValueError('"stt" is reserved for speech-to-text credentials')
        cfg = self.cfg
        old_microphone, old_voice = cfg.microphone, cfg.voice
        changes = {  # every field is checked before any of them changes
            "provider": provider,
            "hotkey": _hotkey(msg["hotkey"]) if msg.get("hotkey") else cfg.hotkey,
            "model": (msg.get("model") or "").strip() or None,
            "base_url": _base_url(msg.get("base_url")),
            "mouse_speed": _speed(msg.get("mouse_speed", cfg.mouse_speed), cfg.mouse_speed),
            "confirm_all_actions": bool(msg.get("confirm_all_actions", cfg.confirm_all_actions)),
            "grab_selection": bool(msg.get("grab_selection", cfg.grab_selection)),
            "voice": bool(msg.get("voice", cfg.voice)),
            "wake_word": bool(msg.get("wake_word", cfg.wake_word)),
            "instructions": _instructions(msg.get("instructions", cfg.instructions)),
            "microphone": str(msg.get("microphone", cfg.microphone) or "").strip(),
            "speak_captions": bool(msg.get("speak_captions", cfg.speak_captions)),
            "speaker_voice": _voice(msg.get("speaker_voice", cfg.speaker_voice), cfg.speaker_voice),
        }
        key = (msg.get("api_key") or "").strip()
        if key and provider not in BACKENDS and not secrets.set_key(provider, key):
            raise RuntimeError(f"Could not save the key for {provider!r} to your credential store")
        for name, value in changes.items():
            setattr(cfg, name, value)
        if self.speaker is not None:
            self.speaker.voice = cfg.speaker_voice
            if not cfg.speak_captions:
                self.hush()
        self.save(self.cfg)
        self.on_saved(self.cfg)
        if cfg.voice != old_voice:
            self._switch_voice()
        elif cfg.microphone != old_microphone and self.recording and not self.muted:
            self._end_listening()  # reopen on the newly chosen microphone, no restart needed
            if self.recorder is not None:
                self.recorder.refresh()
            self.listen()
        old, self.agent = self.agent, None  # rebuilt with the new provider
        if not self.running:  # a running task keeps its client until it finishes
            if old is not None:
                _close(old.client)
            self.prewarm()
        return {"ready": is_ready(self.cfg)}

    def _switch_voice(self) -> None:
        """The user turned spoken commands on or off in Settings."""
        if self.cfg.voice:
            if self.recorder is None:
                self.wire_voice(self)
            self.listen()
        else:
            self.muted = True
            self._end_listening()
        self.emit({"type": "voice", "on": self.cfg.voice})

    def prewarm(self) -> None:
        """Build the agent now and let a slow client (a CLI server) start before the first task."""
        if self.agent is None and is_ready(self.cfg):
            self.agent = self.make_agent(self)
        warm = getattr(getattr(self.agent, "client", None), "warm", None)
        if warm is not None:
            agent = self.agent

            def ahead() -> None:
                try:
                    if self.agent is agent:
                        warm(agent.model, agent.messages, agent.toolbox.schemas())
                finally:
                    if self.agent is not agent and not self.running:  # settings changed meanwhile: leave nothing open
                        _close(agent.client)

            threading.Thread(target=_quietly, args=(ahead,), daemon=True).start()

    def list_models(self, msg: dict) -> list[str]:
        from dekhao.llm import list_models

        provider = msg.get("provider")
        if provider in BACKENDS:
            return []
        explicit = _base_url(msg.get("base_url"))
        active = provider == self.cfg.provider
        if explicit:
            base = explicit
        elif active and self.cfg.base_url:  # the active provider's own endpoint, never another provider's
            base = self.cfg.base_url
        else:
            base = PRESETS[provider][0] if provider in PRESETS else ""
        if not base:
            return []
        # DEKHAO_API_KEY belongs to the active provider: it never goes to an endpoint typed into the request.
        env = os.environ.get("DEKHAO_API_KEY") if active and not explicit else None
        if explicit:
            key = (msg.get("api_key") or "").strip()  # only a key typed for this endpoint, never a saved one
        else:
            key = (msg.get("api_key") or "").strip() or env or secrets.get_key(provider) or ""
        return list_models(base, key)

    def list_microphones(self, _msg: dict) -> list[str]:
        """Input device names for the settings picker; empty when voice support is missing."""
        try:
            if self.recorder is not None and hasattr(self.recorder, "microphones"):
                return list(self.recorder.microphones())
            from dekhao.voice import input_devices

            return input_devices()
        except Exception:
            log.warning("could not list microphones", exc_info=True)
            return []

    def run_task(self, msg: dict) -> None:
        text = str(msg.get("text", "")).strip()
        if not text:
            return
        self.hush()
        if self.running:  # said or typed mid-task: it steers the task under way
            if self.job is not None and not self.job.asking_model:
                self.emit({"type": "status", "text": "Busy. Press Stop to end this first"})
                return
            self.agent.steer(text)
            self.emit({"type": "status", "text": "Got it"})
            return
        answer = self.quick(text)
        if answer is STARTED:
            return
        if answer is not None:
            if step := step_of(answer):
                self.on_done(step)
            self.emit({"type": "finished", "answer": answer})
            return
        if not is_ready(self.cfg):
            self.emit({"type": "status", "text": "Choose a model in Settings first"})
            self.emit({"type": "finished", "answer": ""})
            return
        if self.agent is None:
            self.agent = self.make_agent(self)
        self.running = True
        self.emit({"type": "working", "on": True})
        threading.Thread(target=self._work, args=(text, self._context()), daemon=True).start()

    def _context(self) -> dict:
        """What the model is told about the user's screen, besides the picture."""
        context = {k: v for k, v in self.context.items() if k in ("window", "selection")}
        self.context.pop("selection", None)  # only send the selection once
        if only := self.modes().get("only"):
            context["window"] = f"{only}. The user limits you to this window: the rest of the screen is black and off limits"
        return context

    # -- work of the engine's own ------------------------------------------------

    def run_job(self, work: Callable[[], str]) -> None:
        """Run `work` as a task: the bar shows Stop, and its answer when it returns."""
        self.job = Job()
        self.aside.clear()
        self.running = True
        self.emit({"type": "working", "on": True})
        threading.Thread(target=self._run_job, args=(work,), daemon=True).start()

    def _run_job(self, work: Callable[[], str]) -> None:
        self.captions = []
        try:
            self.wait_for_keyboard()
            with self.at_work():
                answer = work()
        except Exception as e:
            log.exception("job failed")
            answer = f"Something went wrong: {e}"
        self.job, self.running = None, False
        if step := step_of(answer):
            self.on_done(step)
        self.emit({"type": "working", "on": False})
        self.emit({"type": "finished", "answer": answer})

    def wait_for_keyboard(self) -> None:
        """The bar has the keyboard while it is open. Wait until it gave that back, or keys are typed into the bar."""
        if self.aside_seconds:
            if not self.aside.wait(self.aside_seconds):
                log.warning("the bar did not say it stepped aside")
            time.sleep(KEYBOARD_SETTLES)

    def bar_aside(self, _msg: dict) -> None:
        self.aside.set()

    def bar_seen(self, msg: dict) -> bool:
        """Whether the bar is really on screen: macOS can lose a window that Electron still counts as shown."""
        if sys.platform != "darwin":
            return True
        from dekhao import mac

        return any(w["id"] == msg.get("window") for w in mac._windows())

    def job_goes_on(self) -> bool:
        """Between two steps of a job: wait while the user is using the computer; False once they stopped it."""
        job = self.job
        while job is not None and not job.stopped.is_set() and time.monotonic() < job.hold_until:
            job.stopped.wait(0.1)
        return job is not None and not job.stopped.is_set()

    def run_agent(self, text: str) -> str | None:
        """One request to the model from within a job; None when no model is set up."""
        if not is_ready(self.cfg):
            return None
        if self.agent is None:
            self.agent = self.make_agent(self)
        self.job.asking_model = True
        try:
            return self.agent.run(text, self._context())
        finally:
            self.job.asking_model = False

    def hold(self, seconds: float) -> None:
        """The user took the mouse or keyboard: wait until they have been quiet for `seconds`."""
        if self.agent is not None:
            self.agent.hold(seconds)
        if self.job is not None:
            self.job.hold_until = time.monotonic() + seconds

    def _work(self, text: str, context: dict) -> None:
        with self.at_work():
            self._do_work(text, context)

    def _do_work(self, text: str, context: dict) -> None:
        started, failed, agent = time.monotonic(), False, self.agent
        self.captions = []
        log.info("task: %s", private(text))
        try:
            answer = self.agent.run(text, context)
        except Exception as e:
            log.exception("task failed")
            answer, failed = f"Something went wrong: {e}", True
        log.info("answer after %.1f s: %s", time.monotonic() - started, private(answer))
        self.running = False
        if not failed and not agent.stop_event.is_set():
            self.on_done(text)
        self.emit({"type": "working", "on": False})
        self.emit({"type": "finished", "answer": answer})
        if self.speaks and not failed and not self.running and not agent.stop_event.is_set():
            last = closing_caption(answer, self.captions)
            if last:
                self.emit({"type": "overlay", "op": "say", "args": {"text": last}})
                self.speak(last)

    @property
    def speaks(self) -> bool:
        return self.speaker is not None and self.cfg.speak_captions

    def speak(self, caption: str) -> None:
        stopped = self.agent is not None and self.agent.stop_event.is_set()
        if self.speaks and not stopped:
            self.captions.append(caption)
            self.speaker.say(caption)

    def preview_voice(self, msg: dict) -> None:
        """The user picks a voice in Settings: let them hear it, saved or not."""
        voice = _voice(msg.get("voice"), self.cfg.speaker_voice)
        if self.speaker is not None:
            self.speaker.preview(voice, lambda state: self.emit({"type": "preview", "voice": voice, "state": state}))

    def hush(self, _msg: dict | None = None) -> None:
        if self.speaker is not None:
            self.speaker.hush()

    def stop(self, msg: dict) -> None:
        if not self.running or (self.agent is None and self.job is None):
            return
        if self.job is not None:
            self.job.stopped.set()
        if self.agent is not None:
            self.agent.stop()  # first, so speak() refuses a caption that arrives before the hush
        self.hush()
        self._confirm_ok = False
        self._confirm.set()
        self.emit({"type": "status", "text": msg.get("why") or "Stopped"})

    def confirm_answer(self, msg: dict) -> None:
        self._confirm_ok = bool(msg.get("ok"))
        self._confirm.set()

    def voice_start(self, _msg: dict) -> None:
        """The mic button or the shortcut: listen, and take the next sentence as meant for Dekhao."""
        self.hush()
        if self.cfg.voice:
            self.wake()
            self.listen()
        if not self.running:  # a task is about to be said: have the model's connection open by then
            self.prewarm()

    def wake(self) -> None:
        self.awake_until = time.monotonic() + AWAKE_SECONDS

    def listen(self) -> None:
        """Open the microphone for good: every sentence is heard until the user mutes it."""
        with self._listen_lock:  # the watchdog and a settings save can both ask at once
            self._listen()

    def _listen(self) -> None:
        self.muted = False
        if self.recording:
            return
        if self.recorder is None or self.transcribe is None:
            self.emit({"type": "status", "text": 'Voice needs: pip install "dekhao[voice]"'})
            return
        self.early = None  # nothing heard before this start belongs to its first sentence
        self.recording = True
        self.emit({"type": "recording", "on": True})
        if hasattr(self.recorder, "microphone"):
            self.recorder.microphone = self.cfg.microphone
        try:
            self.recorder.start(on_level=lambda level: self.emit({"type": "level", "value": round(level, 3)}),
                                on_done=self._sentence_done, continuous=True, on_pause=self._paused)
        except Exception as e:  # no microphone, or it is in use: check_microphone tries again
            self.recording = False
            self.emit({"type": "recording", "on": False})
            if str(e) != self.mic_error:
                self.emit({"type": "error", "text": f"Could not open the microphone: {e}"})
            self.mic_error = str(e)
            return
        self.mic_error = None

    def check_microphone(self, now: float) -> None:
        """Keep always-on listening alive: reopen the microphone after it was unplugged, the PC slept, or it failed to open."""
        if self.muted or self.recorder is None or self.transcribe is None:
            return
        if self.recording:
            if now - self.recorder.heard_at < MIC_STALL_SECONDS:
                return
            log.warning("no sound from the microphone for %.0f s; opening it again", now - self.recorder.heard_at)
            self._end_listening()
        self.recorder.refresh()  # find microphones plugged in since
        self.listen()

    def voice_stop(self, msg: dict) -> None:
        """Stop listening; transcribe and run the last words, unless the user cancelled."""
        with self._listen_lock:
            self._voice_stop(msg)

    def _voice_stop(self, msg: dict) -> None:
        self.hush()
        self.muted = True
        self.early = None
        if not self.recording:
            return
        self.recording = False
        wav = self.recorder.stop()
        self.emit({"type": "recording", "on": False})
        if msg.get("cancel"):
            return
        self.wake()  # the last words before the mic button are meant for Dekhao
        threading.Thread(target=self._hear, args=(wav,), daemon=True).start()

    def _paused(self, wav: bytes, version: int) -> None:
        """The speaker paused: transcribe now, so the text is ready if that was the end of the sentence."""
        early: Future = Future()
        self.early = (version, early)
        try:
            early.set_result(self.transcribe(wav))
        except Exception as e:
            early.set_exception(e)

    def _sentence_done(self) -> None:
        """The speaker finished: act on that sentence while the microphone keeps listening for the next."""
        if not self.recording:
            return
        early, self.early = self.early, None
        current = early is not None and early[0] == self.recorder.version  # nothing said since that pause
        wav = self.recorder.take()
        threading.Thread(target=self._hear, args=(wav, True, early[1] if current else None), daemon=True).start()

    def _end_listening(self) -> None:
        with self._listen_lock:
            self.early = None  # a pause transcript from this session must not carry over a restart
            if self.recording:
                self.recording = False
                self.recorder.stop()
                self.emit({"type": "recording", "on": False})

    def _hear(self, wav: bytes, listening: bool = False, early: Future | None = None) -> None:
        try:
            text = early.result() if early is not None else self.transcribe(wav)
        except Exception as e:
            log.exception("transcription failed")
            self.emit({"type": "error", "text": f"Could not transcribe: {e}"})
            return
        if not text:  # silence, or noise
            if not listening:
                self.emit({"type": "status", "text": "I didn't catch that"})
            return
        log.info("heard: %s", private(text))
        if QUIT.match(text):
            self.quit()
            return
        if self.asking:  # a review is open: yes or no answers it, anything else waits for the next turn
            answer = YES.match(text) or NO.match(text)
            if answer is None:
                self.run_task({"text": text})
                return
            rest = text[answer.end():].strip(" ,.!?")
            if NO.match(text) and rest:  # "no, write to Alex": deny, and say what to do instead
                self.run_task({"text": rest})
            self.confirm_answer({"ok": bool(YES.match(text))})
            return
        if not self.running and self.cfg.wake_word and time.monotonic() > self.awake_until:
            match = WAKE.match(text)
            if match is None:  # not said to Dekhao
                return
            text = match.group(1).strip()
            if not text:  # "Sky." alone: show the bar; the next sentence is the task
                self.wake()
                self.emit({"type": "summon", "label": ""})
                return
        self.awake_until = 0.0
        self.emit({"type": "transcript", "text": text})
        self.run_task({"text": text})  # a new task, or a change to the running one

    def quit(self) -> None:
        """The user said to close Dekhao: stop work, close the microphone, and tell the app to quit."""
        self.stop({"why": "Closing"})
        self.hush()
        self.muted = True
        self._end_listening()
        self.emit({"type": "quit"})

    def new_chat(self, _msg: dict) -> None:
        if not self.running and self.agent is not None:
            self.agent.reset()
            self.prewarm()

    # -- called by the agent thread --------------------------------------------

    def ask(self, description: str) -> bool:
        """Blocks the agent until the user presses Allow or Deny."""
        self._confirm.clear()
        self.aside.clear()
        self._confirm_ok = False
        self.asking = True
        self.emit({"type": "confirm", "text": description})
        try:
            self._confirm.wait(CONFIRM_TIMEOUT)
        finally:
            self.asking = False
        if self.job is not None and not self.job.asking_model:  # the agent's flag may be left from its last task
            return self._confirm_ok and not self.job.stopped.is_set()
        return self._confirm_ok and not (self.agent and self.agent.stop_event.is_set())


COMMANDS: dict[str, Callable[[Engine, dict], Any]] = {
    "hello": Engine.hello,
    "settings.get": Engine.get_settings,
    "settings.save": Engine.save_settings,
    "models.list": Engine.list_models,
    "microphones.list": Engine.list_microphones,
    "task.run": Engine.run_task,
    "task.stop": Engine.stop,
    "task.confirm": Engine.confirm_answer,
    "chat.new": Engine.new_chat,
    "voice.start": Engine.voice_start,
    "voice.stop": Engine.voice_stop,
    "voice.preview": Engine.preview_voice,
    "voice.hush": Engine.hush,
    "bar.aside": Engine.bar_aside,
    "bar.seen": Engine.bar_seen,
}


def _wire_voice(engine: Engine) -> None:
    """Microphone plus the best transcriber available: Parakeet on this PC, Whisper on this PC while
    Parakeet downloads, else the provider's API."""
    from dekhao import parakeet, voice

    if not voice.available():
        return
    if voice.local_available():
        whisper = voice.LocalWhisper()
        engine.transcribe = whisper.transcribe
        threading.Thread(target=_quietly, args=(whisper.warm,), daemon=True).start()
    else:
        from dekhao.llm import make_stt_client

        def cloud(wav: bytes) -> str:
            return voice.transcribe(make_stt_client(engine.cfg), engine.cfg.stt_model, wav)

        engine.transcribe = cloud
    if engine.cfg.speech_model == "parakeet" and parakeet.runtime_available():  # takes over once it is ready
        threading.Thread(target=_quietly, args=(lambda: _use_parakeet(engine),), daemon=True).start()
    engine.recorder = voice.Recorder(engine.cfg.microphone)
    if engine.speaker is not None:
        engine.recorder.deaf = lambda: engine.speaker.speaking


def _use_parakeet(engine: Engine) -> None:
    """Fetch Parakeet if it is missing, load it, and take over from Whisper for the next sentence."""
    from dekhao import parakeet

    if not parakeet.installed():
        log.info("fetching the Parakeet speech model (about 670 MB, once)")
        parakeet.install()
    model = parakeet.Parakeet()
    model.warm()
    engine.transcribe = model.transcribe
    log.info("speech to text: %s", model.name)


def _close(client) -> None:
    getattr(client, "close", lambda: None)()  # a CLI that runs once per step has nothing to close


def _quietly(fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:  # the first task reports it properly
        log.warning("warm-up failed", exc_info=True)


class JsonOverlay:
    """The overlay as the agent sees it; every call becomes an event for the shell to draw."""

    def __init__(self, emit: Emit, on_say: Callable[[str], None] = lambda text: None) -> None:
        self.emit = emit
        self.on_say = on_say

    def _send(self, op: str, **args) -> None:
        self.emit({"type": "overlay", "op": op, "args": args})

    def point(self, x, y, label):
        self._send("point", x=x, y=y, label=label)

    def annotate(self, shape, geom, text, color):
        self._send("annotate", shape=shape, geom=geom, text=text, color=color)

    def say(self, text):
        self._send("say", text=text)
        self.on_say(text)

    def clear(self):
        self._send("clear")

    def numbers(self, items, seconds):
        self._send("numbers", items=items, seconds=seconds)

    def pulse(self, x, y):
        self._send("pulse", x=x, y=y)

    def move(self, x, y):
        self._send("move", x=x, y=y)

    def style(self, background, color):
        self._send("style", background=background, color=color)


def _stdout_emitter() -> Emit:
    lock = threading.Lock()
    out = sys.stdout

    def emit(event: dict) -> None:
        line = json.dumps(event, ensure_ascii=False)
        with lock:
            out.write(line + "\n")
            out.flush()

    return emit


def serve() -> int:
    """Run the engine on stdin/stdout until the shell closes stdin."""
    from dekhao import context as ctx
    from dekhao.actions import Executor
    from dekhao.agent import Agent
    from dekhao.elements import make_reader
    from dekhao.llm import make_client
    from dekhao.logs import setup_logging
    from dekhao.monitor import InputMonitor
    from dekhao.quick import Quick
    from dekhao.scope import Scope
    from dekhao.screen import capture, enable_dpi_awareness
    from dekhao.speech import make_speaker
    from dekhao.tools import ToolBox

    setup_logging()
    enable_dpi_awareness()  # capture, input and overlay all agree on physical pixels
    sys.stdout.reconfigure(encoding="utf-8")
    emit = _stdout_emitter()
    cfg = load_config()
    scope = Scope(cfg.private_apps)
    executor = Executor(cfg.mouse_speed, scope)
    toolbox = ToolBox(executor, capture=lambda: capture(cfg.screenshot_max_width, cfg.grid and not toolbox.relative,
                                                        cfg.private_apps, scope),
                      overlay=JsonOverlay(emit, on_say=lambda text: engine.speak(text)),
                      reader=make_reader(cfg.private_apps, scope))

    def confirm(description: str) -> bool:
        with monitor.paused():
            handle = ctx.foreground_handle()
            ok = engine.ask(description)
            engine.wait_for_keyboard()
            ctx.focus_handle(handle)  # after a Deny too: the agent's next keys must not land in the bar
        return ok

    def make_agent(engine: Engine) -> Agent:
        _, model, _ = engine.cfg.resolve()
        executor.mouse_speed = engine.cfg.mouse_speed
        toolbox.relative = engine.cfg.relative_coordinates()
        previous = engine.agent

        agent = Agent(make_client(engine.cfg), model, toolbox, max_steps=engine.cfg.max_steps,
                      keep_screenshots=engine.cfg.keep_screenshots, settle_seconds=engine.cfg.settle_seconds,
                      confirm=confirm, confirm_all=engine.cfg.confirm_all_actions, on_event=engine.on_agent_event,
                      instructions=engine.cfg.instructions)
        if previous is not None:  # same conversation, current system prompt
            agent.messages = [agent.messages[0], *previous.messages[1:]]
            agent.guide = previous.guide
        return agent

    engine = Engine(cfg, emit, make_agent)
    engine.quick = quick = Quick(engine, toolbox, executor, scope)
    engine.on_done, engine.modes = quick.done, quick.modes
    engine.confirm = confirm
    engine.aside_seconds = 1.0
    engine.speaker = make_speaker(cfg)
    engine.wire_voice = _wire_voice
    if cfg.voice:
        _wire_voice(engine)

    def on_hotkey() -> None:
        if engine.running:
            engine.stop({"why": "Stopped"})
            return
        context = {"window": ctx.active_window_title(), "handle": ctx.foreground_handle()}
        if engine.cfg.grab_selection and not (scope.on and not scope.in_front()):
            context["selection"] = ctx.grab_selection(engine.cfg.private_apps)
        engine.context = context
        label = [f"In: {context['window'][:60]}"] if context.get("window") else []
        if context.get("selection"):
            label.append(f"Selection: {len(context['selection'])} chars")
        emit({"type": "summon", "label": "  ".join(label)})
        engine.voice_start({})  # the shortcut wakes Dekhao: the next sentence needs no wake word

    def on_takeover(seconds: float) -> None:
        if engine.running:
            engine.hold(seconds)

    monitor = InputMonitor(cfg.hotkey, executor, on_hotkey=on_hotkey, on_stop=lambda why: engine.stop({"why": why}),
                           on_takeover=on_takeover, mouse_interrupt=cfg.mouse_interrupt)

    # Focus goes back to the user's app before the agent acts; Esc and mouse watch it.
    @contextmanager
    def at_work():
        ctx.focus_handle(scope.picked.pid if scope.on else ctx.user_app(engine.context.get("handle")))
        monitor.arm()
        try:
            yield
        finally:
            monitor.disarm()

    engine.at_work = at_work

    def on_saved(saved: Config) -> None:
        if saved.hotkey != monitor.hotkey:
            monitor.stop()
            monitor.hotkey = saved.hotkey
            monitor.start()

    engine.on_saved = on_saved
    ctx.active_window_title()  # loads what it needs now (0.3 s), not when the shortcut is first pressed
    monitor.start()
    emit({"type": "ready", **engine.hello({})})
    if sys.platform == "darwin":
        from dekhao import mac

        missing = mac.missing_permissions(ask=True)
        if missing:
            emit({"type": "error", "text": mac.permission_help(missing)})
    if cfg.voice:
        engine.listen()  # always on, until the user mutes it

    def watch_microphone() -> None:
        while True:
            time.sleep(2)
            engine.check_microphone(time.monotonic())

    threading.Thread(target=watch_microphone, daemon=True).start()
    engine.prewarm()
    for line in sys.stdin:
        if line.strip():
            engine.handle_line(line)
    monitor.stop()
    return 0
