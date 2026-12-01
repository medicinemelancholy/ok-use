# Benchmark plan: ok-use (local install) vs built-in computer use, in Codex

Goal: measure, on the same Windows tasks, how fast and how token-hungry Codex is when it drives the
desktop through **ok-use** versus through **Codex's own computer use**. Record every run with open-edit's
`screen-capture` skill, and fix ok-use / skill bugs found along the way, re-running what they affect.

## Decisions (2026-11-30) — these override the sections below

- Model: `gpt-6.2-sol`, reasoning effort `medium` (the user's Codex default), for every arm.
- Apps are started fresh by the runner before each prompt, centred on screen; the user's Edge window with the
  GitHub page fills the screen behind them.
- Recording: the whole 5120x2160 screen at native size, 60 fps, HEVC NVENC (`wgc.py record-screen`, added to
  the screen-capture skill for this), one session per batch with start/end marks per run.
- Arm isolation (verified in the rollouts' tool lists): computer use is switched by the
  `plugins."(unified-)computer-use@openai-bundled".enabled` entries in `~/.codex/config.toml` (`--disable
  computer_use` does not remove it); ok-use MCP by `-c mcp_servers.ok-use.enabled=false`; the ok-use skill by
  moving `~/.codex/skills/ok-use` aside. The runner restores all three.
- Runs use `codex exec --json -s workspace-write` with network access (needed for the ok-use scripts' loopback
  server), the same for all arms.
- Tasks were lengthened so differences show: T1 eight lines + Replace + Save As; T2 four Calculator results
  across Standard/Scientific/Converter; T3 three orders through one form; T6 three rounds of five targets.
  T4/T5/T7/T8 come after the pilot. Harness: `bench/run.py`, fixtures in `bench/fixtures/`, issues in
  `bench/ISSUES.md`.

## 0. Current state (checked 2026-11-30)

| Item | State | Consequence |
| --- | --- | --- |
| Codex CLI | `codex-cli 0.167.1`; desktop app `OpenAI.Codex_26.1120.6357.0` | both write rollouts to `~/.codex/sessions/YYYY/MM/DD/*.jsonl` with `token_count` events, so tokens come from one source for CLI and desktop runs |
| Codex built-in computer use | feature `computer_use` stable/on; plugins `computer-use@openai-bundled`, `unified-computer-use@openai-bundled` enabled | arm B; switch it off for arm A with `--disable computer_use` (verify in the spike) |
| ok-use | only a dev `.venv` here; no `uv tool` install; not in `~/.codex/config.toml` | install it locally the way users do before arm A runs |
| ok-use skill for Codex | `install.py` writes only `~/.claude/skills/ok-use/SKILL.md`; `~/.codex/skills/` has no ok-use | **known gap #1**: setup should also install the skill for Codex (`~/.codex/skills/ok-use/SKILL.md`). Fix it before benchmarking, or arm A2 can't exist |
| Claude Code built-in computer use | denied in `~/.claude/settings.json` by `ok-use setup` | optional Claude arms need it re-enabled temporarily (ask first) |

## 1. Arms

All arms use the same model, reasoning effort, prompt text and machine state. Each run is a fresh session.

| Arm | Agent | Desktop access | How it's isolated |
| --- | --- | --- | --- |
| **A1** ok-use MCP | Codex | ok-use MCP tools only, skill absent | `--disable computer_use`, skill dir renamed away for the arm |
| **A2** ok-use MCP + skill | Codex | ok-use MCP + skill (scripts via `ok_use.client`) | `--disable computer_use` |
| **B** built-in | Codex | Codex computer use | `-c mcp_servers.ok-use.enabled=false` (or remove the entry for the arm) |
| C/D (optional) | Claude Code | ok-use vs `mcp__computer-use` | `--allowedTools` / settings deny swapped per arm |

A1 vs A2 shows what the skill itself is worth; A vs B is the headline comparison.

**Local install** = what a user gets, built from this checkout:

```powershell
uv build; uv tool install --force .\dist\ok_use-<ver>-py3-none-any.whl
ok-use setup --agent codex --auto-update off     # one UAC prompt (the user approves it)
```

Record `ok-use --version` + git SHA in each result row. `--auto-update off` stops the version changing mid-benchmark.

## 2. Task suite

Each task has a **fixture reset** script, a **prompt** that doesn't name any tool, and a **verifier** that
checks the result from outside the agent (files and app state, never the agent's own claim). The kinds are
chosen to cover `inspect_window`'s plans:

| # | Task | App kind | Verifier |
| --- | --- | --- | --- |
| T1 | Open Notepad, write 3 given lines, save as `C:\bench\out\t1.txt` | accessible_app (WinUI) | file content equals expected |
| T2 | Compute `48213 × 977 − 1234` in Calculator, answer the number | accessible_app (UWP) | answer string + Calculator display read via UIA |
| T3 | Fill a WinForms fixture form (6 fields, a combo, a checkbox), submit | accessible_app (WinForms) | fixture writes `t3.json` on submit; compare |
| T4 | Same form, but the window is **covered** by another window and the user is "typing" (a script typing into Notepad in the foreground) | background test | `t3.json` correct **and** foreground typing log uncorrupted, foreground-steal count |
| T5 | Explorer: in `C:\bench\t5`, rename 3 files by a rule, make a folder, move 2 files into it | accessible_app (Explorer) | directory listing |
| T6 | Custom-drawn canvas fixture (pygame/Win32 GDI): click 5 targets in a stated order | no_tree / game | fixture's hit log |
| T7 | Local HTML form in the user's Edge (already open tab): read a code shown on the page, enter it, submit | user_browser | fixture server's received POST |
| T8 | Read a value out of a settings dialog 3 levels deep (WPF fixture), report it | accessible_app (WPF), read-only | answer string |

Fixtures live in `bench/fixtures/` (WinForms/WPF via PowerShell `Add-Type`, the canvas via pygame or ctypes, the
HTML form via a tiny `http.server`). Use no network or real accounts, and type no secrets.

## 3. Metrics per run

| Metric | Source |
| --- | --- |
| success (0/1) + partial score | verifier |
| wall time: prompt sent → final answer | runner timestamps; cross-check with `task_started`/`task_complete` in the rollout |
| first-action latency | rollout: prompt → first tool call |
| tokens: input, cached input, **uncached input** (= input − cached), output, reasoning | last `token_count.info.total_token_usage` in the rollout |
| tool calls (by name), screenshots taken, image bytes sent | rollout `function_call` / MCP events; ok-use's `server.log` |
| model turns | rollout |
| foreground steals | `bench/fgwatch.py`: polls `GetForegroundWindow` every 50 ms during the run, counts changes not caused by the fixture |
| cursor moved | the same watcher logs `GetCursorPos` deltas |
| human interventions | runner prompt "did you have to help? y/n"; any yes marks the run invalid |

Cold start: the first ok-use call starts the elevated server through the scheduled task. Run one warm-up
call before each timed batch, and measure cold start separately once per arm (3 reps).

## 4. Protocol

- N = 5 reps per (arm × task), order randomized within blocks so drift (thermal state, caches, model load)
  spreads across arms. 8 tasks × 3 arms × 5 = 120 runs, about 4–6 h of machine time.
- Runner: `bench/run.py --arm A2 --task T3 --rep 2`:
  1. reset the fixture, kill stray app windows, set screen layout
  2. `wgc.py mark` "A2-T3-r2 start"
  3. `codex exec --json -m <model> -c model_reasoning_effort=<e> <arm flags> --skip-git-repo-check -C C:\bench\work "<prompt>"`, with stdout saved as `runs/<id>/events.jsonl`
  4. copy the matching rollout file, run the verifier, `mark` "end", append a row to `results.csv`
- Arm B probably needs the **desktop app** (the computer-use plugin ships with it under `cua_node`). The
  spike decides: if `codex exec` can't use computer use, run **every** arm in the desktop app, so
  the harness is identical, driving it with screen-capture `type`/`key enter` and reading tokens from the
  rollouts. In that case the runner sends prompts into the Codex window. That's sending messages in the
  user's app, so it only runs after the user OKs it.
- Same model and effort everywhere. Don't mention ok-use or computer use in prompts; the arms differ only in
  what's available.
- Stop a run at 10 min or 60 tool calls and count it as a failure (time/tokens still recorded).

## 5. Recording (open-edit `screen-capture` skill)

From `E:\projects\open-edit`, one session per batch under
`C:\Users\xuudo\Videos\open-edit\projects\ok-use-bench\source\<batch>\`:

```
python .claude/skills/screen-capture/wgc.py launch "<Codex ChatGPT.exe>" --chromium --title "^ChatGPT$" --session S --name codex
python .claude/skills/screen-capture/wgc.py alias --session S -w app=<fixture window>
python .claude/skills/screen-capture/wgc.py record --session S -w codex -w app      # background
... runner marks each run start/end ...
python .claude/skills/screen-capture/wgc.py stop --session S; ... unpark --session S -w codex
```

- Restarting Codex with `--chromium` needs the user's OK (check that no chat is mid-task). Mask the account
  avatar and collapse Projects/Recents first (per the skill).
- For CLI runs, record a conhost console running the runner as a third window.
- Arm B moves the real cursor and needs the app window on screen: don't park the **target** app in B, and keep
  the same on-screen layout for A so the videos compare.
- Write `bench.json` (the per-run numbers) into the session folder, per "Measuring repeated runs", so the edit
  never reads numbers off the screen. Afterwards, cut per task with `RECORDINGS.md` (`recording_cut.py`) and
  build an A-vs-B side-by-side with the timing/token counters overlaid.

## 6. Fixing bugs as we go

- Every failure or friction (a wrong tool choice, an action with no effect, a confusing error, a skill instruction
  that misled the model, a recorder glitch) gets a line in `bench/ISSUES.md`: run id, video timestamp,
  symptom, suspected owner (**ok-use server**, **ok-use skill text**, **inspect_window plan**,
  **screen-capture skill**, **harness**).
- Triage after each block of runs, not mid-block, so one block is all one version:
  - ok-use bug → fix in this repo, add a test/fixture repro, bump the patch version, rebuild + reinstall the wheel,
    **re-run the affected arm×task cells** (rows keep their version, so before/after shows up in the report).
  - skill text → edit `ok_use/skill.py`; `ok-use skill` (and the Codex copy) reinstalls it.
  - screen-capture/open-edit issue → fix in `E:\projects\open-edit`, separate commit there.
- Known fix to land before the first block: **#1** (setup installs the skill for Codex, and `status` reports it).

## 7. Phases

1. **Spike (½ day)**: build + install the wheel, fix #1, then confirm `--disable computer_use` and
   `mcp_servers.ok-use.enabled=false` really isolate the arms (check the tool list in the rollout), whether
   `codex exec` has computer use, and that rollouts carry token counts for each arm. Run T1 once per arm while recording.
2. **Harness**: fixtures, verifiers, `fgwatch.py`, `run.py`, `report.py`.
3. **Pilot**: 1 rep of every cell; fix the harness and obvious ok-use bugs; freeze version v1.
4. **Main run**: 5 reps, randomized blocks, triage between blocks.
5. **Report**: `report.py` → `results.csv` + summary (median/IQR time, mean uncached/total tokens, success rate,
   steals per arm×task) as a shareable page, plus the cut videos.

## Open decisions for the user

- Which Codex model and reasoning effort to fix for all arms.
- Whether to include the Claude Code arms (C/D), which means temporarily re-enabling `mcp__computer-use`.
- OK to restart the Codex desktop app with `--chromium` and to have the runner send prompts into it.
