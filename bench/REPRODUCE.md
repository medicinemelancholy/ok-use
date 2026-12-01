# Reproducing the agent use comparison: ok-use vs computer use

This benchmark has the same coding agent do the same Windows desktop tasks two ways, then compares pass rate, time, tokens and API cost:

- **ok-use:** ok-use's MCP tools plus its skill, as `ok-use setup` installs them.
- **computer use:** the agent's own built-in computer use, with ok-use turned off.

Two agents are covered:

| Agent | Model | ok-use arm | computer-use arm | Driver |
| --- | --- | --- | --- | --- |
| Codex CLI | gpt-6.2-sol, medium effort | `A2` | `B` | `run.py`, fully scripted |
| Claude Code (desktop app, Code tab) | Haiku 5.5 (`claude-haiku-5-5`), medium effort | `CA` | `CB` | `claude_arm.py`, one session per run |

Results are in [RESULTS.md](RESULTS.md).

## The tasks

Each run starts the app fresh, centred on the screen. A run passes only if the app's real end state is right, checked from outside the agent.

| Task | What the agent must do | How it's checked |
| --- | --- | --- |
| T1 Notepad | Type 8 lines, Replace "beta" with "delta", Save As `C:\bench\out\t1-final.txt` | The saved file's lines |
| T2 Calculator | 4 results: Standard, square root, Scientific `2^20`, Length converter (26.2 miles in km) | The reply's 4 values |
| T3 Order form | Submit 3 orders through a WinForms form (text, combo box, number, radio buttons, checkbox) | The submitted orders the form wrote to JSON |
| T6 Click targets | Click 5 numbered circles in order, for 3 rounds (a Tk canvas, no accessibility tree) | The form's click log |

The exact prompts are in `run.py` (the `prompt` of each `T*` class). The fixtures are `fixtures/BenchForm.cs`, compiled to `state/BenchForm.exe` on first use with the .NET Framework `csc.exe` that ships with Windows, and `fixtures/targets.py`. The circle positions come from `--seed rep+1`, so a given repeat is the same for both arms.

## Requirements

- **Windows 11, with nothing else using the mouse during runs.** The harness logs cursor movement and foreground-window changes in each run. Drop any run where the cursor moved while you weren't the agent.
- **ok-use:**

  ```powershell
  uv tool install ok-use
  ```

  ```powershell
  ok-use setup
  ```

  Approve the one UAC prompt. Setup registers the elevated server and adds the `ok-use` MCP server and skill to Claude Code (`~/.claude.json`, `~/.claude/skills/ok-use`) and to Codex (`~/.codex/config.toml`, `~/.codex/skills/ok-use`).
- **Python with tkinter for the targets fixture:** any CPython 3.10+ from python.org. Set its path if it isn't `E:\Python312\python.exe`:

  ```powershell
  $env:BENCH_FIXTURE_PY = 'C:\Path\To\python.exe'
  ```

  Otherwise ok-use's own Python is used.
- **Codex** (for the Codex comparison): the Codex CLI (`npm i -g @openai/codex`), signed in, with the Codex desktop app's bundled computer-use plugins installed (`computer-use@openai-bundled` in `~/.codex/config.toml`). Set the model in `~/.codex/config.toml`:

  ```toml
  model = "gpt-6.2-sol"
  model_reasoning_effort = "medium"
  ```

- **Claude Code** (for the Claude comparison): the Claude desktop app. Claude Code's computer use works on Windows only in the desktop app's Code tab; the CLI reports it as macOS-only.
- **Optional:** an Edge window showing a GitHub page, to sit behind the apps as background. The harness finds it, fills the screen with it and restores it afterwards.

Run the harness with **ok-use's Python**, which some verifiers need:

```powershell
$okpy = "$env:APPDATA\uv\tools\ok-use\Scripts\python.exe"
```

The commands below use `$okpy` and assume you are in the repository's `bench` folder.

## Codex: ok-use vs computer use

```powershell
& $okpy -W ignore run.py --batch my-codex --reps 5
```

This runs 2 arms x 4 tasks x 5 repeats = 40 runs, shuffled within each repeat. It takes about 1 h 10 min.

For each run, `run.py`:

1. **Switches the arm**, and switches everything back when the batch ends:
   - ok-use (`A2`): Codex's computer-use plugins off in `~/.codex/config.toml`; ok-use MCP and skill on.
   - computer use (`B`): plugins on; ok-use MCP off (`-c mcp_servers.ok-use.enabled=false`); `~/.codex/skills/ok-use` moved to `state/skill-aside/`.
2. **Starts the task's app fresh** in the centre of the screen:
   - leftover fixture windows are closed first, and the new window is found by its own process;
   - Notepad's saved session (`%LOCALAPPDATA%\Packages\Microsoft.WindowsNotepad_8wekyb3d8bbwe\LocalState\TabState` and `WindowState`) is cleared, with a copy of the first one kept in `state/notepad-state-backup`. Otherwise Windows 11 Notepad reopens the last run's tabs, unsaved text and Replace bar;
   - the window is raised above the others and set to the US English keyboard, so an input method can't change typed text, for example a Chinese IME turning "@" into "＠";
   - administrator (elevated) windows that overlap it are minimized; other windows are left alone. Claude Code's computer use hides every app it wasn't granted before each screenshot, but it can't hide an elevated one. It masks that window instead, even when the window is behind the task app, and the mask hides the app.
   - The test apps also get Start-menu entries named after their windows ("Bench Order Form", "Bench Targets"). Claude Code's computer use grants access only to apps on its app list, which it reads when the Claude desktop app starts, so restart the app once after the first run creates them.
3. **Runs Codex** with the task prompt on stdin, in `C:\bench\work`:

   ```
   codex exec --json --skip-git-repo-check -C C:\bench\work --dangerously-bypass-approvals-and-sandbox -
   ```

4. **Checks the result** from outside the agent and closes the app, even if the run crashed.
5. **Reads tokens** from Codex's rollout (`~/.codex/sessions/.../rollout-*.jsonl`, copied into the run folder) and appends a row to `runs/my-codex/results.csv`.

The ok-use server is warmed once at the start of the batch: one shared elevated server, as in real use.

Useful options:

| Option | Use |
| --- | --- |
| `--tasks T3 T6` | Only some tasks |
| `--reps 1 --rep-offset 2` | One repeat, numbered r2 |
| `--skip-done my-codex` | Resume a stopped batch without repeating finished runs. Write to a new batch name, then report with `+` (see Report) |
| `--cold` | Stop the ok-use server before every run, to measure its cold start |

A run stopped by an infrastructure error, such as a Codex error or a usage limit, isn't counted. The log (`> runs/my-codex.log`) says `codex error, not counted` or `harness error`. Re-run it with `--skip-done`.

## Claude Code: ok-use vs computer use

Claude Code's computer use can't be scripted from the CLI on Windows, so each run is a new Code-tab session in the desktop app. `claude_arm.py` does everything around the session.

**Once:** make the work folder and open it in the desktop app once, so the app knows it.

```powershell
New-Item -ItemType Directory -Force C:\bench\work, C:\bench\out
```

**For each run:**

1. Ask for the next run in the shuffled plan (2 arms x 4 tasks x 5 repeats):

   ```powershell
   & $okpy -W ignore claude_arm.py next --batch my-claude
   ```

   It prints something like `CB T3 0  (40 left)`, or `all done`.

2. Prepare the run:

   ```powershell
   & $okpy -W ignore claude_arm.py start --batch my-claude CB T3 0
   ```

   This switches the arm in `~/.claude/settings.json`:
   - ok-use (`CA`): deny `mcp__computer-use`, allow `mcp__ok-use`.
   - computer use (`CB`): deny `mcp__ok-use`, allow `mcp__computer-use`, and move `~/.claude/skills/ok-use` aside.

   It then starts the task's app and prints the prompt (also saved as `runs/my-claude/<run>/prompt.txt`).

3. In the Claude desktop app, start a **new Code-tab session**:
   - folder `C:\bench\work`
   - model Haiku 5.5, effort medium, permission mode Auto
   - message: the prompt, exactly as printed

   In the computer-use arm, allow the app access it asks for. Don't touch the mouse until the session's turn ends.

4. Record the result:

   ```powershell
   & $okpy -W ignore claude_arm.py finish --batch my-claude
   ```

   This reads the new transcript in `~/.claude/projects/C--bench-work/` and sums tokens per model message (input, cache read, cache write, output). It checks the app's state, closes the app and appends a row to `runs/my-claude/results.csv`.

   Time runs from the session's first message to its last assistant message.

**After the last run**, put `~/.claude` back as it was:

```powershell
& $okpy -W ignore claude_arm.py restore
```

Repeat steps 1–4 until `next` prints `all done`. If a run goes wrong, for example you moved the mouse or the session stopped early for an app reason, delete its row from `results.csv` and its folder. `next` will then hand it out again.

## Report

```powershell
python compare.py my-codex
```

```powershell
python compare.py my-claude
```

Each prints the comparison tables in Markdown and writes a chart of the average API cost and time per run: `compare.svg` for Codex, `compare-claude.svg` for Claude Code. Add batches with `+`. For example, `python compare.py my-codex +my-codex-resume` adds the runs of a resumed batch, and a run with the same id replaces the earlier one.

API cost uses each model's standard per-million-token rates:

| Model | Uncached input | Cached input (cache read) | Cache write | Output |
| --- | --- | --- | --- | --- |
| gpt-6.2-sol | $2.00 | $0.10 | billed as input | $10.00 |
| claude-haiku-5-5 | $0.10 | $0.01 | $0.125 (5-minute cache) | $0.50 |

Haiku 5.5's rates are for prompts up to 100K tokens. Longer prompts cost $0.50 input and $2.50 output.

Check the rates against the providers' current price pages before publishing, and edit `PRICES` in `compare.py` if they have changed.

`python report.py <batches>` gives per-cell medians with more columns: output tokens, model calls, screenshots and foreground-window changes.

## Files

| Path | What |
| --- | --- |
| `run.py` | Codex runner, task definitions, setup and verifiers |
| `claude_arm.py` | Claude Code arm switching, start and finish per run |
| `compare.py` | Comparison tables, API cost, chart |
| `report.py` | Raw per-cell medians |
| `fixtures/` | Order form (C#) and click-targets (Tk) test apps |
| `runs/<batch>/<arm>-<task>-r<rep>/` | Per run: `result.json`, the rollout or transcript, and the prompt |
| `runs/<batch>/results.csv` | One row per run |
| `runs/dropped/` | Runs excluded from the results, with the reason for each |
