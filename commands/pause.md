---
description: Turn token-doctor's read guard or output squeezing off or on for this project
argument-hint: "[squeeze|read_guard] [on|off]"
allowed-tools: Bash, Read, Edit, Write
---

The user wants to change token-doctor for this project: $ARGUMENTS

Settings live in `.token-doctor` at the project root, one `key=value` per line:
- `squeeze=off` stops squeezing long command output
- `read_guard=off` stops blocking reads of lockfiles, minified and huge files

If no setting was named, ask which one. Edit or create `.token-doctor` (remove the line to turn a feature back on), then confirm in one line.
For a one-off, the user can also set `TOKEN_DOCTOR_DISABLE=1` in their environment.
