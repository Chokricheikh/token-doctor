---
description: Apply project-specific fixes for the token waste found by the report
allowed-tools: Bash, Read, Edit, Write, Glob, Grep
---

1. Run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/tokendoctor.sh" report --json` for this project.
2. Based on the numbers, propose the fixes that apply, and **ask the user before writing anything**:
   - **Files read again and again** (the same large files read in full several times): add a short "Key files" section to the project's `CLAUDE.md` with one line per file (what it contains and where the important parts are), so Claude can target its reads. If a file is huge, suggest splitting it.
   - **Big generated or vendored files** that keep being read: add them to `.token-doctor`, or if they should never be read, mention them in `CLAUDE.md` as "do not read".
   - **Files the read guard should allow** (for example, the user really works on a big data file): add `allow=<glob>` lines to `.token-doctor`.
   - **Noisy commands** that are not squeezed yet (custom scripts, unusual tools): suggest quieter flags, such as `--quiet`, `-q`, `--silent`, `--reporter=dot`, `--no-progress` or `-v q`, in `CLAUDE.md` or in the project's scripts.
   - **Repeated MCP or documentation fetches**: suggest keeping a short summary in `CLAUDE.md` instead of re-fetching.
   - **Very long sessions**: no file change; explain `/clear` per task and `/compact`.
3. Apply only what the user approves, then summarize what changed in a short list.
