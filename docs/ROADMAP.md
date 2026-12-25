# Jarvis 2030 roadmap

Goal: a JARVIS you can live with. It is fast and never goes silent, learns from you, talks like a person with
real emotion, runs in the background, controls your Linux machine, codes and tests your projects, and looks the part.

Setup this plan is written for: Ubuntu 26.04 on a laptop (i5-8365U, 4 cores, 14 GB RAM, **no GPU**). Sessions installed:
GNOME and KDE Plasma, each on Wayland and X11. Chat model **DeepSeek** (`deepseek-flash`). Voice: going **free and local**. Local models in Ollama: `qwen3:8b`, `akash-coder`, `qwen2.5:1.5b`. Second brain: `~/Desktop/Aakash OS`.

Order: **0 → 1 → 2 → 3 → 4 → 5**. Phase 5 (the look) can run alongside 3–4. Each phase ends with tests passing and a release.

---

## Phase 0: Solid and fast (about 1–2 weeks)

Nothing new gets built until Jarvis stops breaking.

| Problem found | Evidence | Fix |
|---|---|---|
| Duty Officer burns tokens | Every 5 min: ~86k tokens in, 4–5 tokens out (`usage.jsonl`) | Pick the candidate in code (already pure in `duty.mjs`), call the model only when there is one, with a small prompt and no full chat history. Default every 15 min |
| The conversation grows huge | 86k cached tokens per request | Fold old turns sooner, aiming at ~24–32k. Keep long-term facts in memory, not in the live chat |
| Jarvis goes silent when a model fails | Logs: 402/429/auth/"stopped after 5 retries" | Fallback chain: DeepSeek → local `qwen3:8b`. On failure, say out loud what happened and which model took over. `fallbacks` in settings is empty today |
| Voice dies with Gemini | `voiceMode: "live"` uses Gemini Live, and Gemini is out of quota | Voice falls back on its own: local Parakeet speech-to-text → DeepSeek → ElevenLabs |
| Asks for too many tokens | OpenRouter 402: asked for 131072 | Cap output tokens for each model |
| Sidecar crash | `uncaughtException: write EPIPE` ×8 | Guard `send()` and stdout `error`. The shell restarts the sidecar with backoff and Jarvis says "I'm back" |
| Broken installed build | `Cannot find module …/datadir.mjs` | CI smoke test that starts the *bundled* sidecar from the AppImage layout |
| Failing test | `skipallow.test.mjs` after the trust change | Fix how `confirm` handles skipAllow vs risky. Get CI green |
| Commit hook off | Recent commits skip the format | `git config core.hooksPath .githooks` |

Also:
- Speed targets: **first spoken word under 1.5 s** for chat, under 3 s with one tool. Tracked from `usage.jsonl` and shown in the panel.
- A health page: the model, voice, ears, hands and quota for each part, green or red, with a "fix it" button.
- Remove the duplicate 3 MB `Aku_v3_Real_FixedFace.glb` from the repo root.

**Done when:** a 2-hour soak test (talking, Duty running, a model switched off midway) never crashes, never goes silent, and DeepSeek spend for Duty falls by more than 90%.

---

## Phase 1: A brain that learns (about 2–3 weeks)

Already there: a memory pass (facts → `memory.json`), a skill pass (`brain.mjs` `shouldLearn`), the second brain, and trust.

1. **Plan → act → check loop.** For any task with several steps: write a short plan, do one step, check that it worked (a new screenshot, re-reading the file, re-running the test), then go on. Never say "done" without checking.
2. **Lessons from mistakes.** When a task fails or you say "that's wrong", note what went wrong and the fix. The note is added the next time a similar task comes up.
3. **Skills that grow.** A task that worked becomes a saved skill (steps plus checks). Skills carry a version and a success count, and stale ones are retired.
4. **A profile of you.** `Aakash OS/_context/me.md` is kept up to date by Jarvis: projects, habits, people, preferences. You can see every change and undo it.
5. **Long-term memory search.** Old sessions and notes are indexed with a local embedding model in Ollama (e.g. `nomic-embed-text`), so "what did we decide about X last month" works offline.
6. **"What I learned today"** page in the panel, where you can edit or delete anything.
7. **Right model for each job:** small, quick model for chit-chat (`qwen2.5:1.5b` locally or `deepseek-flash`), stronger model for planning, code and checking.

Rules: never learn secrets (redaction already exists), and `_raw` stays read-only.

---

## Phase 2: Human voice with emotion (about 2–3 weeks)

**Ears**
- Streaming partials, smarter end-of-speech detection, and real **barge-in** (you talk over it and it stops at once).
- Echo cancellation so it doesn't hear itself. Words list (your name, project names, Hindi/English mix) to raise accuracy.
- Gemini Live stays as an option when you have quota. It is never the only route.
- **Live** (Listening page, on by default): work starts from partials while you talk, a later correction steers, and the newest screen frame rides with the request. Classic still waits until you finish talking when Live is off.

**Mouth: free local voices, several engines** (picked for a CPU-only laptop)
- **Kokoro-82M** (Apache-2.0, ONNX): the main voice. Natural, faster than real time on CPU, dozens of voices
  (English, and Hindi too).
- **Piper** (MIT): the instant backup. Very fast, flatter, never silent.
- **Chatterbox Turbo** (MIT): "expressive mode" for short emotional lines (laughs, anger, excitement) when it's fast enough
  on this CPU. It gets benchmarked first, and is used only where the delay is acceptable.
- Emotion with every engine: the model tags each sentence with a mood (`reply.mjs` already has `EMOTES`). Each mood sets
  the voice, speed and pitch. Non-speech sounds (laugh, sigh, "hmm") come from a small library of local clips mixed in
  at the tag. ElevenLabs stays as an option you can switch on.
- A personality file: dry wit, loyal, short answers, a joke now and then. An original voice: no cloning of a real actor's voice.

**Conversation feel:** short back-channel replies ("mm-hm", "on it") while it works, and keeping the thread across turns.

---

## Phase 3: Always on, controls your Linux machine (about 3–4 weeks)

**In the background without getting in your way**
- The sidecar runs as a `systemd --user` service with a watchdog, and the UI attaches to it. It survives the overlay closing.
- Heavy jobs run with `nice`/`ionice`, and chores wait until you are idle. It pauses during full-screen apps, meetings and quiet hours.

**Control: typed tools, not raw shell** (faster, safer, more reliable)
- System: volume and mic (`pactl`), Wi-Fi (`nmcli`), Bluetooth, brightness, power, notifications (D-Bus), clipboard.
- Apps and windows: open, close, focus, move (GNOME on Wayland: through a small GNOME Shell extension or D-Bus).
- Packages and services: `apt`, `snap`, `flatpak`, `systemctl --user` (always asks).
- Files: search, move, tidy, with an **undo log** (a copy before every change).
- Browser: tabs, navigation, reading pages through Chrome DevTools.
- Seeing the screen: screenshots plus OCR plus the AT-SPI accessibility tree.

**Sessions**
- **Plasma (X11) is the "full control" session**: `xdotool`, `wmctrl` and the screenshot tools work on every app.
- On Wayland (GNOME or Plasma): the **XDG RemoteDesktop/ScreenCast portal** (you approve once; OK'd) for mouse, keyboard
  and screen. **AT-SPI** for clicking buttons by name, and `ydotool` as a backup. KDE also offers KWin scripting over D-Bus
  for windows.

**Safety levels**: read (free) · change (asks, then trusted after repeats) · destructive (always asks) · forbidden
(passwords, `sudo rm -rf`, banking apps). The fixed rules stay. Today `allowActions` and `skipAllow` are both on, which
skips every question. Once trust learns your patterns, the plan is to turn `skipAllow` back off.

---

## Phase 4: Developer mode, your coding partner (about 3 weeks)

"Jarvis, open my project, run the tests and fix what's failing."

1. Find the project (from the second brain's `projects/` or by name) and detect its stack: `package.json`, `Cargo.toml`, `pyproject.toml`, …
2. Run install and tests in a background terminal. It can also open VS Code and a terminal you can watch.
3. Read the failures, then fix them with the coding agent (gg-coder, already a dependency, on DeepSeek; Claude Code or Codex when signed in).
4. Re-run until the tests pass or 5 tries are used up. All work happens on a **separate git branch or worktree**, so your main copy stays untouched.
5. Show the changes as a card, explain them by voice, and ask before merging or committing.
6. Watch mode: re-run tests on save, and report CI failures on your GitHub repos.
7. Spoken summary: "12 passed, 2 fixed, 1 needs you: the API key is missing."

---

## Phase 5: The new look (about 3–4 weeks, can run alongside 3–4)

**Panel** (today: a single `panel.js` of 1500 lines in plain JS)
- Rebuilt as a HUD: dark glass, glowing accents, smooth motion. It's original and in the spirit of the films, with no Marvel assets.
- Pages: Live status (brain, ears, voice, model, quota, speed) · Activity timeline · Memory and lessons · Skills ·
  Trust and safety · Dev jobs · Voice studio · Settings.
- Built with a small framework (Svelte or Preact + Vite) so it stays maintainable.

**Character (Aku)**: the model already has 5 animations, a rig and **10 face shapes (morph targets)**
- Lip sync from ElevenLabs word and phoneme timing (amplitude as a backup).
- Faces that match the voice's mood: smile, laugh, angry, sad, surprised. Blinking and looking at your cursor.
- A clear look for each state: listening, thinking, working, speaking, sleeping.
- More face shapes and gestures added to the model where needed.

---

## Decisions (made 2026-12-11)

1. Panel framework: **Svelte + Vite**.
2. Voice: **free and local first** (Kokoro, Piper, Chatterbox Turbo). ElevenLabs is optional.
3. Remote-control portal: **approved**. Plasma X11 is used for full control.
4. Freedom: ask until trusted. Risky steps always ask (`trust.mjs` `ALWAYS_ASK_RE`), even with "skip Allow" on.

## Progress (2026-12-11)

**Phase 0: solid and fast** — done
- [x] Duty Officer cooldowns (no more re-running one goal every 5 min); conversation folds at 40k tokens
- [x] EPIPE crash storm fixed; the shell never gives up restarting the sidecar
- [x] Balance and connection errors switch to a backup model; replies capped at 16k output tokens
- [x] `bundle.sh` refuses a bundle that imports local source files; tests green
- [x] Status page (health and speed) in the panel

**Phase 1: brain** — done
- [x] Lessons from mistakes ("Lesson: When …" facts), `recall` across past conversations, verify-and-retry rule
- [ ] Later: embedding search (`nomic-embed-text` in Ollama) once word search isn't enough

**Phase 2: voice** — done
- [x] Kokoro-82M runs locally in its own process (about 2× faster than real time on this CPU); 16 voices in the panel
- [x] Voice cues set the pace; Aku's face follows the voice
- [ ] Later: Piper as an instant fallback; Chatterbox Turbo for emotional lines once a fast enough CPU/GPU is available

**Phase 3: Linux control** — mostly done
- [x] `system` tool: volume, mic, media (MPRIS), Wi-Fi, Bluetooth, brightness, battery, lock, sleep, notifications
- [x] Background agents at nice 10, tests at nice 5
- [ ] Wayland remote-control portal in hands-linux (use the Plasma X11 session for full control until then)

**Phase 4: developer mode** — done
- [x] `run_tests` (npm/pnpm/yarn/bun, cargo, pytest, go, deno, make; monorepos), test → fix → retest loop, branch before editing

**Phase 5: look** — started
- [x] Aku lip sync (mouthOpen) and smiles (mouthSmile) from voice loudness and feeling
- [x] Status page
- [ ] Svelte rebuild of the panel (kept the current LED/CRT panel for now: a rewrite of 1,500 lines is its own project)
- [ ] More face shapes in the model (blink, frown, brows) so anger and sadness show, not only smiles

Rough total: about 4 months of focused part-time work.

## Phase 6 — "Real JARVIS" (planned 2026-12-11)

Done so far in this phase: Telegram phone link (text, voice notes, photos, Allow buttons, /status /screen /stop,
reminders to the phone, message_phone), meaning search for memory, Wayland control through the portal, HUD panel.

| # | Feature | What it does |
|---|---------|--------------|
| A1 | Watchers | "Tell me when X": builds, tests, a website, disk, battery, a process, a file. Fires on the screen or the phone. |
| A2 | Morning / evening briefing | Projects (git, failing tests), calendar, reminders, what Jarvis did overnight; spoken, and sent to the phone. |
| A3 | Routines | "Start work" / "wrap up": apps, project, tabs, music, layout in one go; learned from habits. |
| B1 | Project watch | Runs the related tests on every save; says what broke and offers the fix. |
| B2 | Review before commit | Bugs, debug leftovers, secrets in the diff; writes the commit message. |
| B3 | Explain this error | From the screen, the clipboard or a log, in the project's context. |
| B4 | Git and servers | "What changed since yesterday", PRs, start dev servers and watch their logs. |
| C1 | System doctor | "Why is it slow?": CPU, RAM, disk, startup apps, runaway processes, temperatures; offers fixes. |
| C2 | Cleanup and updates | Caches, Docker leftovers, big old files, apt updates: shows first, asks before changing. |
| C3 | Files by meaning | "That insurance PDF from last month": a meaning index of Documents/Downloads/Desktop. |
| C4 | Window layouts | Named layouts per task. |
| D1 | Interruptible voice | Talk over it to stop or redirect it; it waits while you think. |
| D2 | Mood and wellbeing | Reads stress or tiredness from words and timing; breaks, water, "3 hours straight". |
| D3 | Aku reacts to events | Celebrates passing tests, worried at errors, sleeps when you're away, wakes when you're back. |
| E1 | Email and calendar | Summaries, drafts, scheduling; sends only after Allow. |
| E2 | Web errands | Prices, deliveries, forms: watched, final step confirmed. |
| F1 | Activity timeline + undo | Everything it did, with undo for files and settings. |
| F2 | Privacy switch | One press (or /privacy on the phone): no listening, no screen, until turned back on. |
| G1 | Self-improvement | Weekly review of its own failures and lessons; proposes fixes to its own skills. |
| G2 | Multi-step missions | Long goals split into steps that run in the background and report to the phone. |
| G3 | Presence | Knows if you're at the laptop (idle, lid, phone) and routes speech or phone accordingly. |
