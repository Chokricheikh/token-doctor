---
description: Diagnose where your Claude Code tokens go, by cause, from your local session history
argument-hint: "[--all] [--days N]"
allowed-tools: Bash
---

Run the diagnosis (everything stays on this machine):

```
bash "${CLAUDE_PLUGIN_ROOT}/scripts/tokendoctor.sh" report $ARGUMENTS
```

Without arguments it covers this project over the last 30 days; `--all` covers every project.

Then explain the result to the user in plain words:
1. **The big picture**: how many tokens, and which share is cache re-reads of long conversations. That share is often the biggest lever and is fixed by habits (new session per task, `/compact`), not by tools.
2. **The top 3 causes** from the "real cost" table, each with one concrete fix. Remember that a tool result stays in the conversation and is paid again (from cache) on every later call, so a big output early in a long session costs far more than its size.
3. **What token-doctor already handles automatically** (the read guard and output squeezing), and the total saved so far if shown.
4. **One or two habits** that would help this user most, based on their numbers only. Don't give generic advice the numbers don't support.

Offer `/token-doctor:fix` to apply project-specific fixes.
