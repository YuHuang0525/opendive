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

To have Claude look at the screen and choose the clicks, add an Anthropic API key in Settings > Models. Choosing Anthropic alone defaults to Claude Opus 5.5 and keeps your Live voice selection. Claude Max, Ultra and Team plans [include monthly API credits](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers) you can claim for this.

The app asks for Screen Recording, Accessibility, Input Monitoring and the microphone. Start in **Dry-run** mode: it shows what it would do and clicks nothing. Then turn on **Live** in the menu-bar popover and just talk.

Holding Control+Space to talk also works, but your ChatGPT plan does not cover that kind of speech-to-text. It needs a speech model on your Mac (Settings > Voice) or an OpenAI API key.

**Press Esc twice to stop everything.** Saying "stop" works too while Live is on.

### Deepgram Flux with Claude

1. Open Settings > Models. Under **Deepgram + Claude**, choose **Sonnet 5.5** for everyday commands or **Opus 5.5** for a harder task. The buttons set both models. You can also change transcription independently.
2. Under **Deepgram + Claude API keys**, paste your Deepgram and Anthropic keys into their respective secure fields and click **Save** for each. The app keeps them in your login Keychain. Choose Flux Multilingual for languages other than English.
3. Choose Dry-run and turn on Live. Just talk: try **“What’s on my screen?”** You can start with “Hey Sayfall”, but you don’t have to. “Stop” stops it. Optional spoken replies use Settings > Voice, with the Mac voice as the default.

The menu shows the latest transcript for seven seconds. A sentence with nothing to act on, such as “um” or “okay”, is skipped. You can also type the question in the menu. Turn Live off to close the microphone.

#### Optional local key file for the Mac app

The default store is the login Keychain. For a plaintext file on this Mac, quit Sayfall and create `~/Library/Application Support/Sayfall/.env` with permissions `0600`. Put `DEEPGRAM_API_KEY=` and `ANTHROPIC_API_KEY=` on separate lines with the values after the equals signs. Run `defaults write app.sayfall.mac localEnvKeys -bool true` and reopen Sayfall. The app reads only known API key assignments and never runs the file as a script. It skips the Keychain entirely for provider keys, even if a key is missing. This setting applies to the Mac app and the brain it launches.

For later edits, use **Settings → Models → Open .env**. Save and close the file before sharing your screen, then click **Reload keys**. To use the Keychain again, quit Sayfall and run `defaults delete app.sayfall.mac localEnvKeys`. Switching stores leaves the plaintext file on disk.

Live sends continuous microphone audio to Deepgram over a WebSocket. Deepgram also hears nearby conversation. Sayfall shows live captions and hands each finished sentence to the planner with a screenshot; the planner does nothing when it is not a request. That still uses API credits, so turn Live off when you are not using it. When [Flux detects a possible pause](https://developers.deepgram.com/docs/flux/voice-agent-eager-eot), the planner can already receive the request and screenshot. If you resume speaking, Sayfall discards that draft. It waits for the end of your turn before allowing actions through the normal safety checks. An early request can still consume API credits. Set `head_start = false` to wait before planning.

This setup works without ChatGPT. It leaves Control+Space push-to-talk unchanged. If an OpenAI key is saved, the existing safety checker can still use it. Otherwise the default checker runs locally. Selecting on-device speech recognition disables cloud Live sessions.

To measure latency with synthetic speech and a drawn calculator, run `make bench-voice ARGS="--setups flux-sonnet flux-opus --runs 2"`. This uses API credits and reads the two keys from the shell environment. The benchmark has no access to the app's Keychain entries. Add `--handoff-only` to measure just transcription and turn detection with the Deepgram key.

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

- **Live on:** your microphone streams to your Live provider the whole time, including talk that is not meant for Sayfall. A screenshot can go to your planner when you pause. Turn Live off when you are not using it.
- **Passwords:** password fields are blacked out before a screenshot is sent, and their contents are never read. Treat this as best effort in Chrome and other Chromium browsers.
- **Private mode** (Settings > Privacy) shares one app instead of the whole screen.
- **No telemetry.** Logs stay on your Mac.
- **Fully local:** pick a local model (Ollama, LM Studio) and an on-device speech model, and leave Live off.

Sending, deleting, paying and entering credentials ask you first. These checks help, but they are not a guarantee: a web page could show text meant to mislead the model. Watch it while it works, and do not use it around banking or other sensitive accounts. More in [SECURITY.md](SECURITY.md).

## How the voice works

```mermaid
flowchart LR
    You -->|WebRTC| V[ChatGPT Live]
    You -->|WebSocket| D[Deepgram Flux]
    D -->|each sentence| P[Planner model]
    V -->|your request, as text| P[Planner model]
    S[Screenshot] --> P
    P -->|one command per line| G[Safety check]
    G --> M[Your Mac]
    M -->|new screenshot| S
```

Choose one voice path. ChatGPT Live and Deepgram Flux only hear you. The planner sees the screen and writes the commands. With the ChatGPT plan selected for both, the Codex CLI handles sign-in.

These ChatGPT benchmarks measure the time from the end of speech to the first command, the median of 8 runs each. They do not measure Flux or Claude.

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
live_provider = "chatgpt-live:"  # or deepgram:flux-general-en, deepgram:flux-general-multi, gemini-live:gemini-4-live, openai-realtime:gpt-realtime-2.1
head_start = true                # false: never ask the planner before a request is confirmed
claude_effort = "low"            # how much Claude thinks per step: low, medium, high, xhigh or max
```

The command line does the same work without the app: `.venv/bin/sayfall --help`. It is a dry run unless you pass `--live`.

## Working on it

`make test` runs every test and `make ci` adds the linters. See [CONTRIBUTING.md](CONTRIBUTING.md), which also says how to take in Freefall's fixes. Inside the code many names still say `freefall`, on purpose: it keeps those merges simple.

## License

[MIT](LICENSE). Copyright of the original work stays with the Freefall contributors.
