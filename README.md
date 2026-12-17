# Sayfall

**Say it, and your Mac does it.** Sayfall is a voice and screen agent for macOS. You ask for something out loud; it looks at your screen, then clicks and types until it is done.

It runs on your **ChatGPT plan**, with no API key, or on any other model you choose.

<p align="center">
  <img src="docs/images/demo.gif" width="720" alt="The words &quot;Search the directory for Jev&quot; appear as a yellow caption. A pointer shaped like a speech bubble clicks the search field, types Jev, presses Search, and turns green when the result is there.">
</p>

Your words are yellow and Sayfall's are white, like subtitles that show who is speaking.

> Sayfall is a fork of [Freefall](https://github.com/walidboulanouar/freefall) by Walid Boulanouar and contributors, under the [MIT license](LICENSE). The Mac app, screen control and safety checks are theirs. Sayfall adds [voice over WebRTC](#how-the-voice-works) and a faster planner, and is Mac only. It is an independent project, not affiliated with Freefall or OpenAI.

## Try it

You need an Apple silicon Mac with macOS 14 or later, the Command Line Tools (`xcode-select --install`) and [uv](https://docs.astral.sh/uv/) or Python 3.12. There is no download yet, so build it from this folder:

```bash
make demo     # a scripted dry run in the terminal: nothing is clicked, no account needed
make app      # build Sayfall.app
make open     # open it
```

To use your ChatGPT plan, install the [Codex CLI](https://developers.openai.com/codex), run `codex login` once, then pick **Use my ChatGPT plan** in Settings > Models.

To have Claude look at the screen and choose the clicks instead, add an Anthropic API key in Settings > Models. It uses Claude Opus 5.5 unless you pick another model. Claude Max, Ultra and Team plans [include monthly API credits](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers) you can claim for this. Live voice still runs on your ChatGPT plan.

The app asks for Screen Recording, Accessibility, Input Monitoring and the microphone. Start in **Dry-run** mode: it shows what it would do and clicks nothing. Then turn on **Live** in the menu-bar popover and just talk.

Holding Control+Space to talk also works, but your ChatGPT plan does not cover that kind of speech-to-text. It needs a speech model on your Mac (Settings > Voice) or an OpenAI API key.

**Press Esc twice to stop everything.** Saying "stop" works too while Live is on.

| Mode | What it does |
|---|---|
| Dry-run | Shows the plan. Clicks and types nothing. |
| Background | Works inside another app while your pointer stays where it is. |
| Drive | Uses your real mouse and keyboard. Moving the mouse stops it. |
| Guide | Explains and points at things. Never acts. |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-dark.png">
    <img src="docs/images/setup-light.png" width="470" alt="A setup page titled Let Sayfall see, hear and act, with three permissions to allow: Accessibility, Screen Recording and Microphone.">
  </picture>
  &nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/panel-dark.png">
    <img src="docs/images/panel-light.png" width="250" alt="The menu-bar panel. The request Search for Jev is in large yellow letters at the top, with the mode, the steps so far and a Stop button below.">
  </picture>
</p>

### What the pointer is telling you

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/pointer-dark.png">
    <img src="docs/images/pointer-light.png" width="720" alt="Seven pointers. Black: idle, listening or thinking. Yellow: clicking or typing. Orange: waiting for you before a risky step. Red: something went wrong. Green: done.">
  </picture>
</p>

### When it shows instead of does

In Guide mode Sayfall draws on your screen and leaves the clicking to you.

<p align="center">
  <img src="docs/images/guide.png" width="640" alt="An app window with Sayfall's drawings over it: a numbered step, a yellow box around the Search button, a circle around one result and an arrow to the Send button, each with a short label.">
</p>

These are sample screens with made-up data.

### Setting up and rebuilding

`make doctor` says what is missing and how to fix it. Rebuilding the app makes macOS forget its permissions; `make app-stable` keeps them.

## What leaves your Mac

Sayfall sends your screen to the model you choose while it works. With your ChatGPT plan, that is OpenAI.

- **Live on:** your microphone streams to OpenAI the whole time, including talk that is not meant for Sayfall. A screenshot can go to your model whenever you pause, even if you were not asking for anything. Turn Live off when you are not using it.
- **Passwords:** password fields are blacked out before a screenshot is sent, and their contents are never read. Treat this as best effort in Chrome and other Chromium browsers.
- **Private mode** (Settings > Privacy) shares one app instead of the whole screen.
- **No telemetry.** Logs stay on your Mac.
- **Fully local:** pick a local model (Ollama, LM Studio) and an on-device speech model, and leave Live off.

Sending, deleting, paying and entering credentials ask you first. These checks help, but they are not a guarantee: a web page could show text meant to mislead the model. Watch it while it works, and do not use it around banking or other sensitive accounts. More in [SECURITY.md](SECURITY.md).

## How the voice works

```mermaid
flowchart LR
    You -->|voice, WebRTC| V[Voice model]
    V -->|your request, as text| P[Planner model]
    S[Screenshot] --> P
    P -->|one command per line| G[Safety check]
    G --> M[Your Mac]
    M -->|new screenshot| S
```

The voice model only hears you. The planner sees the screen and writes the commands. Both run on your ChatGPT plan through the Codex CLI, and Sayfall never sees your sign-in.

Three things make it quick. Times are from the end of speech to the first command, the median of 8 runs each with the real models:

| | First command |
|---|---|
| WebRTC voice with Freefall's original planner settings | 5.4 s |
| + a faster model, with commands run as they are written | 3.6 s |
| + a head start: planning begins when you pause, before the request is confirmed | **2.8 s** |

The head start's answer is used only if the confirmed request is identical, and nothing runs before that. These runs used computer speech, a drawn calculator and dry-run mode, so expect different numbers at a real desk. The raw runs are in [`benchmarks/webrtc/`](benchmarks/webrtc/); `make bench-voice` repeats them and uses some of your plan's allowance.

**Limits.** Codex marks this voice interface experimental, so a Codex update can break it (tested with 0.177.4). It needs UDP, which some VPNs and company networks block. A session lasts up to about two hours. The voice model sometimes answers a request itself instead of passing it on; Sayfall notices and passes it on anyway.

## Settings

Most are in the app. The rest go in `~/.config/sayfall/config.toml`:

```toml
provider = "chatgpt:"            # the planner; or anthropic:..., gemini:..., openrouter:..., ollama:...
live_provider = "chatgpt-live:"  # the voice; or gemini-live:gemini-4-live, openai-realtime:gpt-realtime-2.1
head_start = true                # false: never ask the planner before a request is confirmed
claude_effort = "low"            # how much Claude thinks per step: low, medium, high, xhigh or max
```

The command line does the same work without the app: `.venv/bin/sayfall --help`. It is a dry run unless you pass `--live`.

## Working on it

`make test` runs every test and `make ci` adds the linters. See [CONTRIBUTING.md](CONTRIBUTING.md), which also says how to take in Freefall's fixes. Inside the code many names still say `freefall`, on purpose: it keeps those merges simple.

## License

[MIT](LICENSE). Copyright of the original work stays with the Freefall contributors.
