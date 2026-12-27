import './fonts';
import './bar.css';
import logo from '../logo.svg';
import type { BarMode, EngineEvent } from '../shared/ipc';

// Say a task or type it in the bar, which then shows what Dekhao is doing and what it found.
// With voice on, the microphone is always on and the bar also shows what it heard.

const FEED_LINES = 6;
const api = window.dekhao;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;

const root = $('.bar');
const card = $('.card');
const input = $<HTMLTextAreaElement>('.ask__input');
const heard = $('.sr'); // the same words as in the input, for screen readers
const context = $('.context');
const feed = $('.feed');
const confirmBox = $('.confirm');
const confirmText = $('.confirm__text');
const answer = $('.answer');
const answerText = $('.answer__text');
const pillStatus = $('.pill__status');
$<HTMLImageElement>('.ask__logo').src = logo;

const mics = [...document.querySelectorAll<HTMLButtonElement>('.mic')]; // the bar's and the pill's
const HINTS = { listening: 'Say or type what you want', muted: 'Type what you want' };

let mode: BarMode = 'idle';
let listening = false;

function setListening(on: boolean): void {
  listening = on;
  root.dataset.listening = String(on);
  for (const mic of mics) {
    mic.setAttribute('aria-pressed', String(on));
    mic.setAttribute('aria-label', on ? 'Turn the microphone off' : 'Turn the microphone on');
    if (!on) mic.style.setProperty('--level', '0');
  }
  input.placeholder = on ? HINTS.listening : HINTS.muted;
}

/** With voice switched off in Settings there is no microphone button. */
function setVoice(on: boolean): void {
  root.dataset.voice = String(on);
}

function show(text: string): void {
  input.value = text;
  heard.textContent = text;
}

interface Modes {
  only?: string | null;
  learning?: { name: string; steps: number } | null;
}

/** The window Dekhao keeps to, and the workflow it is being taught, for as long as they last. */
function setModes({ only, learning }: Modes): void {
  const steps = learning?.steps === 1 ? '1 step' : `${learning?.steps ?? 0} steps`;
  const texts: Record<string, string> = {
    only: only ? `Only ${only}` : '',
    learning: learning ? `Learning “${learning.name}”, ${steps}` : '',
  };
  for (const [name, text] of Object.entries(texts)) {
    const chip = $(`[data-mode-of="${name}"]`);
    chip.hidden = !text;
    chip.querySelector('.mode__text')!.textContent = text;
  }
  $('.modes').hidden = !only && !learning;
}

function submit(): void {
  const text = input.value.trim();
  if (!text) return;
  clearRun();
  api.command('task.run', { text });
}

function startWorking(): void {
  clearRun();
  context.hidden = true;
  pillStatus.textContent = 'Looking at the screen';
  setMode('working');
}

function setMode(next: BarMode): void {
  mode = next;
  root.dataset.mode = next;
  confirmBox.hidden = next !== 'confirm';
  answer.hidden = next !== 'done';
  sendLayout();
  if (next === 'confirm') $<HTMLButtonElement>('[data-action="allow"]').focus();
  if (next === 'idle' || next === 'done') {
    input.focus();
    input.select(); // typing replaces the last task
  }
}

function sendLayout(): void {
  api.layout(mode, Math.ceil(card.getBoundingClientRect().height) + 28);
}

function note(kind: string, text: string): void {
  if (!text || feed.lastElementChild?.textContent === text) return;
  const line = document.createElement('li');
  line.dataset.kind = kind;
  line.textContent = text;
  feed.append(line);
  while (feed.children.length > FEED_LINES) feed.firstElementChild?.remove();
  pillStatus.textContent = text;
}

function clearRun(): void {
  feed.replaceChildren();
  answerText.textContent = '';
}

function decide(ok: boolean): void {
  api.command('task.confirm', { ok });
  setMode('working');
}

const handlers: Record<string, (event: EngineEvent) => void> = {
  summon: (event) => {
    if (mode === 'working' || mode === 'confirm') return;
    const label = String(event.label ?? '');
    context.textContent = label;
    context.hidden = !label;
    show('');
    if (mode === 'done') clearRun();
    setMode('idle');
  },
  status: (event) => note('status', String(event.text ?? '')),
  tool: (event) => note('tool', String(event.text ?? '')),
  say: (event) => note('say', String(event.text ?? '')),
  error: (event) => note('error', String(event.text ?? '')),
  confirm: (event) => {
    confirmText.textContent = String(event.text ?? '');
    setMode('confirm');
  },
  modes: (event) => setModes(event as Modes),
  voice: (event) => setVoice(Boolean(event.on)),
  recording: (event) => setListening(Boolean(event.on)),
  level: (event) => {
    const level = String(Math.min(Number(event.value) || 0, 0.2));
    for (const mic of mics) mic.style.setProperty('--level', level);
  },
  transcript: (event) => {
    const text = String(event.text ?? '');
    if (mode === 'working' || mode === 'confirm') note('you', text && `“${text}”`); // a change, said mid-task
    else show(text);
  },
  working: (event) => {
    if (event.on && mode !== 'working') startWorking();
    if (!event.on && (mode === 'working' || mode === 'confirm')) setMode('done'); // also covers an engine restart
  },
  finished: (event) => {
    const text = String(event.answer ?? '');
    answerText.textContent = text;
    answerText.toggleAttribute('hidden', !text);
    setMode('done');
  },
};

api.onEvent((event) => handlers[event.type]?.(event));

document.addEventListener('click', (event) => {
  const say = (event.target as HTMLElement).closest<HTMLElement>('[data-say]')?.dataset.say;
  if (say) api.command('task.run', { text: say });
  const action = (event.target as HTMLElement).closest<HTMLElement>('[data-action]')?.dataset.action;
  if (action === 'settings') api.ui('settings:open');
  if (action === 'mic') {
    if (listening) api.command('voice.stop', { cancel: true }); // mute
    else api.command('voice.start');
  }
  if (action === 'stop') api.command('task.stop');
  if (action === 'allow') decide(true);
  if (action === 'deny') decide(false);
  if (action === 'new-chat') {
    api.command('chat.new');
    clearRun();
    show('');
    setMode('idle');
  }
});

input.addEventListener('keydown', (event) => {
  // Shift+Enter is a new line. While composing, Enter picks a word in an input method.
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  submit();
});

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (mode === 'confirm') decide(false);
  else if (mode === 'idle' || mode === 'done') api.ui('bar:hide');
});

new ResizeObserver(sendLayout).observe(card);
setListening(false);
setMode('idle');
// The engine may have opened the microphone before this page loaded.
void api.request('hello').then((reply) => {
  const hello = reply as { listening?: boolean; voice_on?: boolean; modes?: Modes };
  setListening(Boolean(hello.listening));
  setVoice(hello.voice_on !== false);
  setModes(hello.modes ?? {});
});
