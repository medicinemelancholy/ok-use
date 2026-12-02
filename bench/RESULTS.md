# Agent use comparison: ok-use vs computer use

The same agent did four Windows desktop tasks two ways:

- **ok-use:** the default install, ok-use's MCP tools plus its skill (`ok-use setup` installs both).
- **computer use:** the agent's own built-in computer use, with ok-use turned off.

Two agents were tested with their respective built-in computer-use baselines.

| Agent | Model | Runs |
| --- | --- | --- |
| Codex CLI (`codex exec`, full access) | gpt-6.2-sol, medium effort | 5 per task and arm (40) |
| Claude Code CLI (`claude --print`, auto mode) | Haiku 5.5, medium effort | 5 ok-use runs per task (20) |
| Claude Code Desktop (Code tab, auto mode) | Haiku 5.5, medium effort | 4 per task and arm in the original batch (32) |

The original runs used ok-use 0.1.2 from 2026-11-30 to 2026-12-01. Both CLI ok-use batches use the build from commit `c740c17` on 2026-12-02, unreleased at the time and released as ok-use 1.0.0 and share a warm ok-use server. The comparison uses the saved computer-use runs. [REPRODUCE.md](REPRODUCE.md) describes the benchmark setup.

## Summary

- **Both agents averaged** (the README chart, [compare-all.svg](compare-all.svg)): ok-use was 3.9x cheaper ($0.033 against $0.131 per run) and 1.7x faster (54 s against 92 s), passing 39/40 runs against 36/36. Each agent's average per run counts equally.
- **Codex: ok-use wins.** It was 3.7x cheaper ($0.056 against $0.203 per run), 2.2x faster (53 s against 114 s) and used 5.9x fewer tokens. It was cheaper and faster on every task, and passed 20/20 runs, as did computer use. With ok-use 0.1.2 it had been 2.4x cheaper and 1.4x faster; the re-run uses a build that fixes the wasted calls found in Codex's runs.
- **Claude Code CLI with Haiku 5.5.** ok-use passed 19/20 and averaged $0.0115 in estimated API cost and 55 s per run. The saved Desktop computer-use runs passed 16/16 and averaged $0.0580 and 71 s. Click targets was the only slower task for ok-use in this comparison.
- **Original Claude Desktop runs.** ok-use 0.1.2 passed 15/16 and averaged $0.112 and 92 s. A Save As bug caused the Notepad failure. The subsequent [four-run Desktop pilot](#claude-code-after-optimizing-ok-use) passed 4/4 after the first round of optimizations.

## Codex (gpt-6.2-sol, medium)

![Codex: average API cost and time per run](compare.svg)

| average per run | ok-use | computer use | ok-use vs computer use |
| --- | --- | --- | --- |
| passed | 20/20 | 20/20 | |
| API cost | $0.0555 | $0.2032 | 3.7x cheaper |
| time | 53 s | 114 s | 2.2x faster |
| tokens | 157k | 928k | 5.9x fewer |

**Per task (average per run)**

| task | passed: ok-use / computer use | API cost: ok-use / computer use | time: ok-use / computer use | tokens: ok-use / computer use |
| --- | --- | --- | --- | --- |
| T1 Notepad | 5/5 / 5/5 | $0.0690 / $0.2139 (3.1x cheaper) | 58 / 99 s (1.7x faster) | 181k / 821k (4.5x fewer) |
| T2 Calculator | 5/5 / 5/5 | $0.0572 / $0.1075 (1.9x cheaper) | 56 / 110 s (2.0x faster) | 171k / 505k (3.0x fewer) |
| T3 Order form | 5/5 / 5/5 | $0.0454 / $0.2424 (5.3x cheaper) | 51 / 133 s (2.6x faster) | 113k / 1,268k (11.2x fewer) |
| T6 Click targets | 5/5 / 5/5 | $0.0502 / $0.2489 (5.0x cheaper) | 45 / 114 s (2.5x faster) | 164k / 1,119k (6.8x fewer) |

### Codex: what changed in ok-use

Codex's ok-use runs with 0.1.2 passed, but its transcripts showed calls spent on finding out how ok-use behaves. The build used for the re-run (commit `c740c17`) fixes each one:

- **Drop-down lists (order form):** Codex expanded the Country list and hunted for the item, needing a coordinate click and a foreground fallback. The skill now says to pick the item by its text on the combo box (`element_action(select, value="Norway")`), which ok-use already did in the background.
- **"would bring its window to the front" (Calculator, order form):** the skill now says to retry such an action with `allow_focus_change=True`, so a script no longer stops on it.
- **Status label (order form):** `element_text` returned the label's accessible name ("Status"), not its text ("Submitted 1"), so Codex checked each submit with a screenshot. It now reads a label's own text.
- **Calculator's mode menu:** `invoke` on its list items reported success and changed nothing. `invoke` on a list, tab or tree item without an Invoke pattern now selects it.
- **Capped lists (Calculator):** a helper searching an unfiltered `find_elements` list (capped at 40) missed the "Eight" button. Scripts now see the truncation note, and the skill says to look elements up by name.
- **Click targets (Tk):** `inspect_window` advised background clicks first, which Tk's canvas drops. Tk windows now get a plan with foreground clicks from the start.

| average per run (Codex, ok-use) | 0.1.2 | `c740c17` |
| --- | --- | --- |
| passed | 19/20 | 20/20 |
| API cost | $0.0854 | $0.0555 |
| time | 80 s | 53 s |
| tokens | 291k | 157k |
| model calls | 11.3 | 6.3 |

The order form gained most: 3.1x fewer tokens, 4.4 model calls instead of 12.2, and no screenshots (3.6 per run before). Click targets took 4.8 screenshots per run instead of 8.

**Secondary: ok-use without the skill (A1)** (MCP tools only, one tool call per action; not the default install; run with ok-use 0.1.2, not re-run)

| average per run | passed | API cost | time | tokens |
| --- | --- | --- | --- | --- |
| ok-use without the skill | 20/20 | $0.1260 (1.6x cheaper than computer use) | 68 s (1.7x faster) | 490k (1.9x fewer) |

The tools-only arm (ok-use's MCP tools without the skill, A1) wasn't re-run on Notepad. Its Notepad runs started from the previous run's Notepad session (see Method), so its numbers are only a rough guide.

## Claude Code CLI (Haiku 5.5, medium)

Batch `main-claude-cli` follows the task order and five repeat seeds in `main-codex-v2`. The reference is the 16 saved built-in computer-use runs from the Claude Desktop batch `main-claude`.

![Claude Code CLI ok-use and saved Desktop computer use, average API cost and time per run](compare-claude.svg)

| Average per run | ok-use CLI | Saved Desktop computer use | Relative result |
| --- | --- | --- | --- |
| Passed | 19/20 | 16/16 | |
| Estimated API cost | $0.0115 | $0.0580 | 80% lower |
| Time | 55.3 s | 70.8 s | 22% lower |
| Tokens | 690k | 1,523k | 55% fewer |

| Task | Passed, CLI / Desktop | Estimated API cost, CLI / Desktop | Mean time, CLI / Desktop | Tokens, CLI / Desktop |
| --- | --- | --- | --- | --- |
| T1 Notepad | 5/5 / 4/4 | $0.0112 / $0.0506 | 46.8 / 64.9 s | 736k / 1,197k |
| T2 Calculator | 4/5 / 4/4 | $0.0124 / $0.0724 | 59.3 / 72.5 s | 706k / 1,709k |
| T3 Order form | 5/5 / 4/4 | $0.0085 / $0.0771 | 36.4 / 97.5 s | 475k / 2,052k |
| T6 Click targets | 5/5 / 4/4 | $0.0138 / $0.0319 | 78.6 / 48.2 s | 842k / 1,136k |

- **Notepad:** all five saves verified. Haiku hit at least one background menu invocation error in every run and recovered each time.
- **Calculator:** Haiku used four or five batches in every run. The failed run printed the four expected values, then appended a second set of labeled explanations. The verifier used the later lines and scored it 0/4. The result is included as scored.
- **Order form:** all 15 submissions verified without screenshots. Haiku still averaged 23.6 individual element actions per run, so batching each submission is an opportunity to reduce calls.
- **Click targets:** all five runs finished. Haiku averaged 20.6 images and used no batches. Runs took 45–156 s, with window-focus changes during the slowest run. Batching predictable clicks within each round is the clearest speed opportunity.

### Matched ok-use CLI runs

Both agents ran the same four tasks with five repeats each. This table includes process startup for both CLIs. Each estimate uses the respective model's API rates.

| Agent | Passed | Mean process time | Model calls per run | Tokens per run | Estimated API cost per run |
| --- | --- | --- | --- | --- | --- |
| Claude Code CLI, Haiku 5.5 medium | 19/20 | 58.8 s | 17.6 | 690k | $0.0115 |
| Codex CLI, gpt-6.2-sol medium | 20/20 | 52.5 s | 6.3 | 157k | $0.0555 |

## Claude Code Desktop (original 0.1.2 runs)

| average per run | ok-use | computer use | ok-use vs computer use |
| --- | --- | --- | --- |
| passed | 15/16 | 16/16 | |
| API cost | $0.1124 | $0.0580 | 1.9x dearer |
| time | 92 s | 71 s | 1.3x slower |
| tokens | 3,223k | 1,523k | 2.1x more |

**Per task (average per run)**

| task | passed: ok-use / computer use | API cost: ok-use / computer use | time: ok-use / computer use | tokens: ok-use / computer use |
| --- | --- | --- | --- | --- |
| T1 Notepad | 3/4 / 4/4 | $0.2825 / $0.0506 (5.6x dearer) | 157 / 65 s (2.4x slower) | 6,436k / 1,197k (5.4x more) |
| T2 Calculator | 4/4 / 4/4 | $0.0814 / $0.0724 (1.1x dearer) | 85 / 73 s (1.2x slower) | 2,531k / 1,709k (1.5x more) |
| T3 Order form | 4/4 / 4/4 | $0.0199 / $0.0771 (3.9x cheaper) | 50 / 98 s (1.9x faster) | 1,395k / 2,052k (1.5x fewer) |
| T6 Click targets | 4/4 / 4/4 | $0.0657 / $0.0319 (2.1x dearer) | 76 / 48 s (1.6x slower) | 2,528k / 1,136k (2.2x more) |

- **Notepad:** ok-use averaged 6.4M tokens and 157 s per run. Every ok-use run fought the Save As dialog (the bug above), and one never saved the file. Another passed only after its first saves wrote over `t1.txt` and created a stray file, which it then deleted, probably from the shell, though the task said not to.
- **Order form:** ok-use filled each field with `element_action`, needing no screenshots, so it was cheaper and faster.
- **Calculator and click targets:** ok-use pressed one button per tool call (up to 72 calls) and took many screenshots. Computer use batched its clicks.
- **Long prompts:** 299 of the 784 model calls had prompts over 100K tokens, which Haiku 5.5 bills at 5x. This hits whichever arm builds the longer context, so costs are priced call by call.

## Claude Code after optimizing ok-use

The Haiku runs showed what made ok-use expensive for a model that doesn't load the skill:
- **Model calls cost the most.** Every Claude Code call resends about 74K tokens of fixed context, so cost follows the number of model calls. ok-use averaged 33 per run against computer use's 16: one action per call, often followed by a screenshot.
- **No way to group actions.** Computer use has `computer_batch`; ok-use had no equivalent outside the skill's scripts.

Changes in ok-use (in the working copy, not yet released):
- **`batch` tool:** runs a list of ok-use steps in one call, such as all of a form's fields plus Submit, a run of calculator buttons, or one round's clicks.
- **Server instructions:** they now put the number of calls first: "put every predictable sequence into ONE batch call", and "check once at the end, not after every action".
- **Save As fix:** setting the file name with `set_value` or `set_text` now sends the change notice that typing sends, so Save uses the new name.
- **Typing fixes:**
  - Foreground typing is paced. Windows 11 Notepad garbled fast input: runs of repeated characters and out-of-order lines.
  - Background typing sends Enter as a key, because Notepad dropped the line breaks.
  - `set_value` works on Notepad's editor.
  - A refused focus now explains that a text field can be filled without focus.

One run per task with the optimized ok-use (batch `main-claude-opt`, Haiku 5.5, same setup). Each cell shows API cost / time / model calls:

| task | ok-use optimized | ok-use before (avg of 4) | computer use (avg of 4) |
| --- | --- | --- | --- |
| T1 Notepad | $0.024 / 55 s / 20 | $0.283 / 157 s / 62 | $0.051 / 65 s / 12 |
| T2 Calculator | $0.048 / 70 s / 21 | $0.081 / 85 s / 27 | $0.072 / 73 s / 17 |
| T3 Order form | $0.015 / 40 s / 12 | $0.020 / 50 s / 17 | $0.077 / 98 s / 22 |
| T6 Click targets | $0.014 / 44 s / 10 | $0.066 / 76 s / 28 | $0.032 / 48 s / 12 |
| **average** | **$0.025 / 52 s / 16** | $0.112 / 92 s / 33 | $0.058 / 71 s / 16 |

- **Result:** all 4 runs passed. The optimized ok-use was 2.3x cheaper and 1.4x faster than computer use with Haiku, and 4.4x cheaper than ok-use before the changes.
- **Batch use:** Haiku used `batch` in the order form, click-targets and Calculator runs.
- **Small sample:** this is one run per task, so it shows the direction, not a settled number.
- **Notepad run:** it ran before the background-typing fixes, so it typed in foreground mode.

## Method

- **Tasks:**
  - T1: type 8 lines in Notepad, Replace, Save As.
  - T2: four Calculator results, including Scientific mode and the Length converter.
  - T3: submit three orders through a WinForms order form.
  - T6: click 15 numbered targets in order, over 3 rounds.
- **Checking:** the harness verifies Notepad's saved file, the submitted orders, and the click log. Calculator scores the four labeled answer lines and records the converter's display when available.
- **API cost:** standard rates per million tokens. Prices are from third-party price lists and the Claude API reference, not checked against the providers' own pages.
  - gpt-6.2-sol: $2.00 uncached input, $0.10 cached input, $10.00 output. Codex's logs don't report cache writes, so they're priced as input.
  - claude-haiku-5-5: $0.10 input, $0.01 cache read, $0.125 cache write (5 minutes), $0.50 output, and 5x all of these for a call whose prompt is over 100K tokens.
- **Run order:** shuffled per repeat. Arms are switched by turning the agent's computer use and ok-use's MCP server and skill on and off.
- **Resolution:**
  - Codex: the Calculator, order form and click-targets runs are a mix of 5120x2160 (`main-codex`) and 2560x1600 (`main-codex-2k`, `main-codex-fix`) runs. Its Notepad runs were all re-run at 5120x2160 (`main-codex-t1`). The ok-use re-run (`main-codex-v2`, `main-codex-v2b`) was all at 5120x2160.
  - Claude Code CLI ran at 2560x1600. The saved Claude Desktop baseline ran at 5120x2160.
- **Claude Code runs:** each CLI run used a fresh Claude Code 2.1.330 process in `C:\bench\work`, with auto permission mode, the ok-use skill, and a strict MCP configuration exposing only ok-use. The saved baseline used fresh Desktop Code-tab sessions, each with its own app-access grant. The Claude comparison measures first user message to last assistant message. For CLI-to-CLI comparisons, elapsed process time includes startup for both agents.
- **Dropped runs:** listed with reasons in `runs/dropped/results.csv`, and each re-run.
  - Codex: 6 runs where the mouse moved while the agent worked, and one harness error (a crashed attempt left its finished targets window open).
  - Codex ok-use re-run (`main-codex-v2`): 5 runs where other apps on the desktop (a script manager and a game automation tool) took the foreground, or the cursor moved. All 5 had passed; they were re-run in `main-codex-v2b`.
  - Claude Code, setup problems found and fixed during the batch:
    - Computer use couldn't find the test apps by name. They now get Start-menu entries named like their windows.
    - An administrator window (Clash Verge) overlapping the form was masked over it. Overlapping administrator windows are now minimized.
    - The app changes "@" in a session prompt to "＠". The order-form task text is now read from a file, for both arms.
    - One run's access dialog was interrupted.
  - Notepad, both agents: Windows 11 Notepad reopened the previous run's session, with unsaved text, a filled-in Replace bar and an error popup. The harness now clears Notepad's saved session before each Notepad run. All Claude Notepad runs, and Codex's ok-use and computer-use Notepad runs, were re-run.
- **Regenerate:**
  - `python bench/compare.py main-codex +main-codex-2k +main-codex-fix +main-codex-t1 +main-codex-v2 +main-codex-v2b` prints the Codex tables and writes `compare.svg`. Leave out the last two batches for the ok-use 0.1.2 numbers.
  - `python bench/compare.py main-claude main-claude-cli` prints the Claude tables and writes `compare-claude.svg`. The second batch supplies the CLI ok-use rows, and the first supplies the saved Desktop computer-use rows.
  - `python bench/compare.py --all main-codex +main-codex-2k +main-codex-fix +main-codex-t1 +main-codex-v2 +main-codex-v2b -- main-claude main-claude-cli` writes `compare-all.svg`, the mean of the two agents, for the README.
  - `python bench/report.py` with the same arguments gives per-arm medians.

In the raw data:
- Codex: ok-use is arm A2, computer use is B and ok-use without the skill is A1.
- Claude Code: ok-use is CA and computer use is CB.

## Cold start (batch `cold-2k`, T2, 3 reps per arm, ok-use server stopped before every run)

| arm | passed | median time s | Codex start-up (median) | first desktop call | later calls |
| --- | --- | --- | --- | --- | --- |
| A1 | 3/3 | 76 | 5.7 s (warm runs: 6.9 s) | 0.1 s | 0.2 s |
| A2 | 3/3 | 74 | 8.0 s (warm: 5.3 s) | 1.2 s | 3.0 s |
| B | 3/3 | 116 | 8.0 s (warm: 7.0 s) | 0.7 s | 3.3 s |

ok-use's cold start (~1.2 s to launch the elevated server) does not show up: the stdio bridge starts the server
as soon as Codex spawns it, in parallel with Codex's own start-up, so the server is ready before the first tool
call. Start-up differences between cold and warm runs are within run-to-run noise.

# Pilot results (2026-11-30, ok-use 0.1.2, gpt-6.2-sol medium, 1 rep per cell)

Batches: `pilot2` (T1, T2, T6) and `pilot2-t3` (T3 re-run with the exe form). Full-access `codex exec` for every arm. Medians of 1 rep — directional only; the main run uses 5 reps.

| task | arm | ok | time s | tokens | uncached in | out | model calls | images | fg changes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | A1 | 1/1 | 94 | 767,801 | 58,770 | 1,959 | 24 | 0 | 4 |
| T1 | A2 | 1/1 | 127 | 399,953 | 31,103 | 2,130 | 16 | 2 | 2 |
| T1 | B | 1/1 | 121 | 850,745 | 59,173 | 1,684 | 25 | 15 | 2 |
| T2 | A1 | 1/1 | 59 | 319,242 | 20,106 | 1,024 | 10 | 1 | 0 |
| T2 | A2 | 1/1 | 79 | 237,044 | 22,840 | 1,724 | 9 | 0 | 0 |
| T2 | B | 1/1 | 109 | 456,640 | 35,135 | 1,025 | 15 | 22 | 0 |
| T3 | A1 | 1/1 | 84 | 512,061 | 41,633 | 1,692 | 16 | 22 | 0 |
| T3 | A2 | 1/1 | 113 | 254,307 | 19,867 | 2,376 | 10 | 4 | 0 |
| T3 | B | 1/1 | 219 | 1,944,975 | 68,335 | 1,952 | 32 | 24 | 4 |
| T6 | A1 | 1/1 | 37 | 216,284 | 31,237 | 471 | 7 | 10 | 0 |
| T6 | A2 | 1/1 | 50 | 188,659 | 18,161 | 770 | 8 | 6 | 2 |
| T6 | B | 1/1 | 117 | 603,993 | 30,057 | 1,136 | 22 | 36 | 0 |

| arm | passed | total time s | total tokens | total uncached input |
| --- | --- | --- | --- | --- |
| A1 | 4/4 | 273 | 1,815,388 | 151,746 |
| A2 | 4/4 | 369 | 1,079,963 | 91,971 |
| B | 4/4 | 566 | 3,856,353 | 192,700 |

Recordings (5120x2160 HEVC, run start/end marks in `timeline.json`): `C:\Users\xuudo\Videos\open-edit\projects\ok-use-bench\source\pilot2\screen.mp4` (394 MB) and
`...\source\pilot2-t3\screen.mp4` (234 MB).

## Antigravity (arm G), test run — not part of the comparison

The benchmark compares ok-use with computer use. Antigravity offers its agent no computer use (its tools are
files, shell, subagents, web search and MCP), so arm G has no baseline and is left out of the comparison. Its
runs (`agy-test2`, `main-G`: 20/20 passed) are kept for reference only. In all of them it used ok-use through the
skill's `ok_use.client` scripts, never the MCP tools.

Antigravity's agent, Gemini 4 Hydrogen (Medium), Turbo permissions, ok-use MCP + skill (batch `agy-test2`, after a
restart so the MCP server loaded). Token counts are decoded from Antigravity's conversation store (no published
schema), so treat them as approximate.

| task | arm | ok | time s | tokens | uncached in | out | model calls |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T3 | G | 3/3 orders | 87 | 307,066 | 50,105 | 5,007 | 13 |

It had ok-use's MCP tools (through Antigravity's `call_mcp_tool`) but chose the skill's scripts (`ok_use.client`:
91 `element_action`, 21 `find_elements` calls in its code). The first try (`agy-test`, before the restart, skill
only) also passed, in 162 s / 660k tokens.

## Start-up cost

ok-use's real use: one elevated server, started once, shared by every agent session until it has been idle for
30 minutes. The runner warms it once per batch, which matches that.

| | ok-use | Codex computer use |
| --- | --- | --- |
| server cold start (once per 30 min idle) | 1.1 s (3 runs: 1.13 / 1.12 / 1.11 s); warm call through the server ~4 ms | no shared server |
| Codex start-up per session, incl. MCP/plugin spawn (median) | A1 8.0 s, A2 10.1 s | 9.5 s |
| first desktop call vs later calls (median) | A1 0.1 vs 0.2 s; A2 1.0 vs 1.2 s | 0.6 vs 0.7 s |
| prompt to first desktop action | A1 ~5 s; A2 ~10 s (reads the skill) | ~10 s (reads its skill and docs every session) |

Computed by `python bench/startup.py pilot2 pilot2-t3` (from rollout timestamps); the cold start with `ok-use stop`
then a timed first call. All of it is already inside each run's wall time except ok-use's once-per-idle cold start.

### Computer use warms up in every session

Codex starts computer use's `cua_repl` runtime per session and its Windows helper on the first request (first
call 0.6 s vs 0.7 s later: cheap). The real warm-up is the reading its skill asks for before any action, every
session:

| per session, before the first desktop action | computer use (B) | ok-use + skill (A2) | ok-use MCP only (A1) |
| --- | --- | --- | --- |
| docs read into context | ~5.8k–8.3k tokens (SKILL.md, guidance, api, confirmations) | ~1.4k–1.5k tokens (SKILL.md) | none |
| first desktop action at | 14–22 s | ~10 s (one run 20 s) | ~5 s |

Those tokens stay in context and are re-sent with every later model call of the session (mostly as cached input).
