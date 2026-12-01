<div align="center">

# token-doctor

[![test](https://github.com/Chokricheikh/token-doctor/actions/workflows/test.yml/badge.svg)](https://github.com/Chokricheikh/token-doctor/actions)

**Find out where your Claude Code tokens really go, and stop the waste.**

A diagnosis built from your own sessions, plus two safe automatic fixes. 100% local: nothing leaves your machine.

</div>

---

## Why

Usage trackers tell you **how much** you spent. They don't tell you **why**. Was it the lockfile Claude read three times, the 1,000-line build log, or the session you never restarted?

token-doctor reads your local Claude Code transcripts and answers that, by cause. Then it fixes the causes it can fix safely.

## Install

```
/plugin marketplace add Chokricheikh/token-doctor
/plugin install token-doctor@token-doctor
```

Then run **`/token-doctor:report`**.

## 1. The diagnosis

```
Tokens (exact, from the API usage records):
  input     412.5M   (new 9.1k · cache writes 3.8M · cache re-reads 408.7M)
  output      1.6M   over 1904 API calls

Most expensive sessions:
    351.2M   1210 calls  Refactor the checkout flow
     28.4M    140 calls  Add payment tests

What filled the context, ranked by real cost:
  cause                         added  calls  re-read later     ≈ cost
  Bash npm test                184.0k     61         152.3M      15.5M
  Bash sed -n                   96.3k    240          88.1M       8.9M
  Read src/api/server.ts        31.2k      6          22.7M       2.3M
  …

Diagnosis:
  • 99% of your input tokens are the same long conversations re-read on every call.
    Start a new session when you switch tasks, and use /compact in long ones.
  • Same files read again in full in one session: ~118k tokens …
  • Noisy command output: `npm test` ~184k …
```
*(illustrative numbers)*

What makes it different:
- **Exact totals** come from the API usage records in your transcripts, deduplicated (each response is stored several times).
- **"Re-read later"**: a tool result stays in the conversation, so it is paid again (from cache) on **every later call**. A 20k-token log early in a 2,000-call session costs far more than its size. The ranking accounts for that.
- **Causes, not tools**: files read again and again, lockfiles, minified files, noisy commands (grouped even behind `cd dir && …`), repeated MCP fetches, screenshots, subagents, and sessions that should have been split.
- **Subagents** are included (`<session>/subagents/*.jsonl`).

`/token-doctor:fix` turns the diagnosis into project-specific fixes (a "key files" section in `CLAUDE.md`, allow-lists, quieter flags), and asks you before writing anything.

## 2. Squeezed command output (automatic)

When a build, test, install or lint command prints a wall of text, Claude sees **the head, the tail and every error line**, in order. The **full output is saved to a log file** whose path is given to Claude, so nothing is lost.

A real MSVC build with one broken file:

| | lines | ≈ tokens |
|---|---|---|
| Raw output | 999 | 29,600 |
| What Claude sees | 66 | 1,900 (**−94%**), with all 5 error lines kept |

It is built to be safe:
- **It never rewrites your commands**: the command runs exactly as Claude wrote it, with your normal permissions. Only what Claude reads afterwards is shortened, using the `PostToolUse` → `updatedToolOutput` hook API. On Claude Code versions without that API, the hook is simply ignored.
- **Exit codes, stderr and the interrupted flag are preserved.**
- **Only noisy commands** (npm, cargo, go, dotnet, cmake, pytest, docker, … even behind `cd x &&`) are squeezed above 4,000 characters. Anything else is only capped above 40,000 characters, so `cat`-ing a normal file is never touched.
- **Repeated errors are deduplicated** (500 copies of the same warning count once).
- **It is fast**: a pure-bash fast path skips Python for the vast majority of calls.

## 3. Read guard (automatic)

It stops Claude from reading whole files that are pure token waste:
- lockfiles: `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `Cargo.lock`, `poetry.lock`, `go.sum`, …
- minified bundles and source maps: `*.min.js`, `*.map`, …
- any file over 256 KB

Claude gets a clear reason and an alternative ("use Grep, or Read with offset/limit"), so it adapts instead of failing. Targeted reads (with `limit`) are always allowed. Allow anything with `allow=` in `.token-doctor`.

## Commands

| Command | |
|---|---|
| `/token-doctor:report [--all] [--days N]` | Diagnosis for this project, or all projects |
| `/token-doctor:fix` | Project-specific fixes, applied only after you approve them |
| `/token-doctor:stats` | Tokens saved so far by the automatic fixes |
| `/token-doctor:pause` | Turn squeezing or the read guard off for a project |

## Configuration

Optional `.token-doctor` file at your project root:

```ini
allow=data/fixtures/*.json    # never block reading these (repeatable)
max_read_kb=256               # size above which whole-file reads are blocked
squeeze_chars=4000            # noisy command output above this is squeezed
hard_cap_chars=40000          # any command output above this is squeezed
squeeze=off                   # turn squeezing off for this project
read_guard=off                # turn the read guard off for this project
```

`TOKEN_DOCTOR_DISABLE=1` turns every hook off. Squeezed logs are kept in the plugin's data folder (the latest 200).

## Works well with

- [rtk](https://github.com/rtk-ai/rtk) compresses command output with per-tool filters. token-doctor is complementary: it diagnoses causes from your history, guards reads, and squeezes whatever is left. If you use both, rtk's output is usually already short, and token-doctor leaves it alone.
- [ccusage](https://github.com/ccusage/ccusage) tracks spend over time; token-doctor explains it.

## Requirements

git, bash and Python 3.8+ (standard library only). Works on Windows, macOS and Linux.

## Also by the same author

[done-gate](https://github.com/Chokricheikh/done-gate) · [cpp-kit](https://github.com/Chokricheikh/cpp-kit) · [perf-gate](https://github.com/Chokricheikh/perf-gate) · [ai-cpp-kit](https://github.com/Chokricheikh/ai-cpp-kit) · [llmtap](https://github.com/Chokricheikh/llmtap)

## License

MIT
