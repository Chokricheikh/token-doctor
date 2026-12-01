#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chokricheikh
# token-doctor - https://github.com/Chokricheikh/token-doctor

"""token-doctor: find out where your Claude Code tokens go, and stop the waste.

Commands:
  report [--days N] [--all] [--json]   diagnose token use by cause from your local session transcripts
  stats                                tokens saved so far by the hooks
  post-bash                            (PostToolUse hook) squeeze huge, noisy Bash output; full log kept on disk
  guard-read                           (PreToolUse hook) stop reads of lockfiles, minified, source-map and huge files

Everything runs locally. Nothing leaves your machine.

Config: optional .token-doctor file at the project root (key=value):
  allow=<glob>            files the read guard must never block (repeatable)
  squeeze=off             disable output squeezing for this project
  read_guard=off          disable the read guard for this project
  max_read_kb=256         files larger than this need offset/limit
  squeeze_chars=4000      noisy command output above this many characters is squeezed
  hard_cap_chars=40000    any command output above this is squeezed (head + tail + errors)
Environment: TOKEN_DOCTOR_DISABLE=1 turns every hook off.
"""
import fnmatch
import glob
import hashlib
import json
import os
import re
import sys
import time
from collections import defaultdict

CHARS_PER_TOKEN = 4.0  # standard rough estimate for code and logs

LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "bun.lock", "cargo.lock", "poetry.lock",
             "pipfile.lock", "uv.lock", "composer.lock", "gemfile.lock", "go.sum", "packages.lock.json", "podfile.lock",
             "pubspec.lock", "mix.lock", "flake.lock", "gradle.lockfile"}
MEDIA_RE = re.compile(r"\.(png|jpe?g|gif|webp|bmp|ico|svg|pdf)$", re.I)
MINIFIED_RE = re.compile(r"\.(min\.(js|css|mjs)|bundle\.js|chunk\.js|map)$", re.I)
GENERATED_DIR_RE = re.compile(r"(^|[\\/])(node_modules|dist|\.next|\.nuxt|out|coverage|__pycache__|\.venv|venv|vendor|"
                              r"target[\\/](debug|release)|bin[\\/](Debug|Release)|obj)([\\/]|$)")

# Commands whose output is mostly noise when it is long: installs, builds, tests, linters, logs.
NOISY_RE = re.compile(
    r"^\s*(?:\w+=\S+\s+)*(?:sudo\s+)?(?:"
    r"npm|pnpm|yarn|bun|npx|pip3?|uv|poetry|pipenv|conda|cargo|go|mvn|\./mvnw|gradle|\./gradlew|dotnet|msbuild|"
    r"make|mingw32-make|ninja|cmake|ctest|meson|bazel|pytest|python3?\s+-m\s+(?:pytest|pip|unittest)|tox|nox|"
    r"jest|vitest|mocha|playwright|cypress|tsc|eslint|ruff|mypy|flake8|pylint|black|prettier|rubocop|bundle|rake|"
    r"composer|php\s+artisan|phpunit|flutter|dart|swift|xcodebuild|docker|docker-compose|podman|kubectl|helm|"
    r"terraform|apt(?:-get)?|brew|choco|winget|journalctl|gh\s+run\s+view)\b")
ERROR_RE = re.compile(r"(error|Error|ERROR|fatal|FATAL|FAIL|Fail(ed|ure)|panic|Traceback|Exception|exception:|"
                      r"undefined reference|unresolved|cannot find|not found|No such file|denied|warning: |WARN|"
                      r"✗|✕|×|AssertionError|expected|Expected|Received|^\s+at \S+ \(|^E\s{2,}|^\s*-->|\bline \d+)")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def est_tokens(chars):
    return int(round(chars / CHARS_PER_TOKEN))


def human(n):
    n = float(n)
    for unit, div in (("M", 1e6), ("k", 1e3)):
        if abs(n) >= div:
            return "%.1f%s" % (n / div, unit)
    return "%d" % n


def data_dir():
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or os.environ.get("TOKEN_DOCTOR_DATA") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"),
        "token-doctor")
    os.makedirs(base, exist_ok=True)
    return base


def read_config(root):
    cfg = {"allow": []}
    path = os.path.join(root or ".", ".token-doctor")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = (x.strip() for x in line.split("=", 1))
                    if k == "allow":
                        cfg["allow"].append(v)
                    else:
                        cfg[k] = v
    return cfg


def record(event, saved_tokens, detail):
    try:
        with open(os.path.join(data_dir(), "stats.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": int(time.time()), "event": event, "saved": int(saved_tokens), "detail": detail[:120]}) + "\n")
    except OSError:
        pass


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def hook_input():
    try:
        return json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return {}


# ---------------------------------------------------------------------------
# PreToolUse: read guard
# ---------------------------------------------------------------------------

def read_block_reason(path, offset, limit, cfg):
    """Return a reason string if reading `path` whole would waste tokens, else None."""
    if not path or not os.path.isfile(path):
        return None
    rel = path.replace("\\", "/")
    for pat in cfg.get("allow", []):
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(os.path.basename(path), pat) or fnmatch.fnmatch(rel, "*/" + pat):
            return None
    if limit:  # a targeted read is always fine
        return None
    if MEDIA_RE.search(path):  # images and PDFs are read as media, not as text: their byte size says nothing about tokens
        return None
    size = os.path.getsize(path)
    name = os.path.basename(path).lower()
    hint = ("Use Grep to find what you need in it, or Read with offset/limit for a specific part. "
            "If the user really wants the whole file, they can allow it in .token-doctor (allow=%s)." % os.path.basename(path))
    if name in LOCKFILES:
        return "token-doctor: %s is a lockfile (%s, ~%s tokens). %s" % (os.path.basename(path), human(size) + "B", human(est_tokens(size)), hint)
    if MINIFIED_RE.search(name) and size > 20 * 1024:
        return "token-doctor: %s is minified or generated (~%s tokens of unreadable code). %s" % (os.path.basename(path), human(est_tokens(size)), hint)
    max_kb = float(cfg.get("max_read_kb", 256))
    if size > max_kb * 1024:
        where = " in a generated folder" if GENERATED_DIR_RE.search(path) else ""
        return "token-doctor: %s is %sB%s (~%s tokens). %s" % (os.path.basename(path), human(size), where, human(est_tokens(size)), hint)
    return None


def cmd_guard_read():
    data = hook_input()
    if os.environ.get("TOKEN_DOCTOR_DISABLE") == "1":
        return 0
    cfg = read_config(data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR"))
    if cfg.get("read_guard") == "off":
        return 0
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ""
    reason = read_block_reason(path, ti.get("offset"), ti.get("limit"), cfg)
    if reason:
        record("read-blocked", est_tokens(os.path.getsize(path)), os.path.basename(path))
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                     "permissionDecisionReason": reason}})
    return 0


# ---------------------------------------------------------------------------
# PostToolUse: squeeze noisy Bash output
# ---------------------------------------------------------------------------

def squeeze(text, head=15, tail=40, max_errors=40):
    """Keep the head, the tail, and every line that looks like an error or a failure, in order."""
    lines = text.splitlines()
    if len(lines) <= head + tail + 10:
        return text, len(lines)
    keep = set(range(head)) | set(range(len(lines) - tail, len(lines)))
    errs = [i for i in range(head, len(lines) - tail) if ERROR_RE.search(lines[i])]
    seen = set()
    for i in errs:
        key = re.sub(r"\d+", "#", lines[i].strip())
        if key in seen:
            continue
        seen.add(key)
        keep.update((i, i + 1) if i + 1 < len(lines) - tail else (i,))
        if len(seen) >= max_errors:
            break
    out, last = [], -1
    for i in sorted(keep):
        if i != last + 1:
            out.append("    … [%d lines omitted] …" % (i - last - 1))
        out.append(lines[i])
        last = i
    return "\n".join(out), len(lines)


def save_log(command, stdout, stderr):
    d = os.path.join(data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    # keep the 200 most recent logs
    old = sorted(glob.glob(os.path.join(d, "*.log")))
    for f in old[:-199]:
        try:
            os.remove(f)
        except OSError:
            pass
    name = "%s-%s.log" % (time.strftime("%Y%m%d-%H%M%S"), hashlib.sha1((command + str(time.time())).encode()).hexdigest()[:6])
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8", errors="replace") as fh:
        fh.write("$ %s\n\n%s" % (command, stdout))
        if stderr:
            fh.write("\n--- stderr ---\n%s" % stderr)
    return path


def cmd_post_bash():
    data = hook_input()
    if os.environ.get("TOKEN_DOCTOR_DISABLE") == "1":
        return 0
    cfg = read_config(data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR"))
    if cfg.get("squeeze") == "off":
        return 0
    resp = data.get("tool_response")
    if not isinstance(resp, dict) or resp.get("isImage"):
        return 0
    stdout, stderr = resp.get("stdout") or "", resp.get("stderr") or ""
    command = ((data.get("tool_input") or {}).get("command") or "").strip()
    total = len(stdout) + len(stderr)
    noisy = bool(NOISY_RE.search(strip_cd(command)))
    limit = int(cfg.get("squeeze_chars", 4000)) if noisy else int(cfg.get("hard_cap_chars", 40000))
    if total <= limit:
        return 0
    new_out, n_out = squeeze(stdout)
    new_err, n_err = squeeze(stderr)
    kept = len(new_out) + len(new_err)
    if kept >= total * 0.8:  # not worth it
        return 0
    log = save_log(command, stdout, stderr)
    note = ("\n[token-doctor] Output squeezed from %d lines (~%s tokens) to the head, the tail and every error line "
            "(~%s tokens). The full output is in %s; read it only if you need a part that was omitted.\n"
            % (n_out + n_err, human(est_tokens(total)), human(est_tokens(kept)), log))
    record("bash-squeezed", est_tokens(total - kept), command)
    emit({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": {
        "stdout": new_out + note, "stderr": new_err, "interrupted": bool(resp.get("interrupted")),
        "isImage": False}}})
    return 0


# ---------------------------------------------------------------------------
# Report: where did the tokens go?
# ---------------------------------------------------------------------------

def project_slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


def transcript_files(root, days, all_projects):
    base = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude"), "projects")
    if all_projects:
        dirs = [d for d in glob.glob(os.path.join(base, "*")) if os.path.isdir(d)]
    else:
        slug = project_slug(root)
        dirs = [d for d in glob.glob(os.path.join(base, "*")) if os.path.basename(d) == slug
                or os.path.basename(d).startswith(slug + "--claude-worktrees")]
    cutoff = time.time() - days * 86400
    files = []
    for d in dirs:
        for f in glob.glob(os.path.join(d, "**", "*.jsonl"), recursive=True):
            if os.path.getmtime(f) >= cutoff:
                files.append(f)
    return sorted(files)


def result_chars(content):
    if isinstance(content, str):
        return len(content), False
    total, image = 0, False
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    total += len(b.get("text") or "")
                elif b.get("type") == "image":
                    image = True
                    total += 1600 * CHARS_PER_TOKEN  # a screenshot costs roughly 1.5k tokens
    return total, image


CD_PREFIX_RE = re.compile(r"""^(?:\s*(?:cd|Set-Location|pushd)\s+(?:"[^"]*"|'[^']*'|\S+)\s*(?:&&|;|\n)\s*)+""")


def strip_cd(command):
    """'cd app && npm test', 'cd x; npm test', 'cd x<newline>npm test' -> 'npm test'."""
    return CD_PREFIX_RE.sub("", command.strip())


def cause_key(name, inp, cwd):
    inp = inp or {}
    if name == "Read":
        p = inp.get("file_path") or "?"
        try:
            if cwd and os.path.normcase(p).startswith(os.path.normcase(cwd)):
                p = os.path.relpath(p, cwd)
            elif os.path.isabs(p):
                p = os.path.basename(p)  # outside the project (temp files, screenshots): the name is enough
        except ValueError:
            pass
        return "Read", p.replace("\\", "/")
    if name in ("Bash", "PowerShell"):
        cmd = strip_cd(inp.get("command") or "")
        words = re.findall(r"[^\s|;&]+", cmd)[:2]
        return name, " ".join(words) or "?"
    if name in ("Grep", "Glob"):
        return name, "(searches)"
    if name in ("Agent", "Task"):
        return "Subagent", inp.get("subagent_type") or "general"
    if name in ("WebFetch",):
        m = re.match(r"https?://([^/]+)", inp.get("url") or "")
        return "WebFetch", m.group(1) if m else "?"
    if name.startswith("mcp__"):
        return "MCP", name
    return name, ""


def analyze(files):
    usage_by_msg = {}
    sessions = set()
    causes = defaultdict(lambda: {"chars": 0, "calls": 0, "carry": 0, "images": 0})
    reads = defaultdict(int)  # (session, path) -> count
    reread_waste = defaultdict(int)
    big = []
    sub_tokens = 0
    titles = {}
    per_session = defaultdict(lambda: {"tokens": 0, "calls": 0, "project": ""})
    for f in files:
        is_sub = os.sep + "subagents" + os.sep in f or "/subagents/" in f
        tool_uses = {}
        results = []  # (index in api-call order, key, chars)
        api_calls = 0
        sess = None
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"custom-title"' in line:
                    try:
                        d = json.loads(line)
                        titles[d.get("sessionId")] = d.get("customTitle") or ""
                    except ValueError:
                        pass
                    continue
                if '"message"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                sess = d.get("sessionId") or sess
                m = d.get("message")
                if not isinstance(m, dict):
                    continue
                cwd = d.get("cwd") or ""
                if d.get("type") == "assistant":
                    mid = m.get("id") or d.get("uuid")
                    u = m.get("usage") or {}
                    if mid not in usage_by_msg:
                        api_calls += 1
                        ps = per_session[sess]
                        ps["calls"] += 1
                        ps["project"] = ps["project"] or os.path.basename(os.path.dirname(f) if not is_sub else
                                                                           os.path.dirname(os.path.dirname(os.path.dirname(f))))
                    usage_by_msg[mid] = (u, is_sub, sess)
                    for b in m.get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            tool_uses[b.get("id")] = (b.get("name") or "?", b.get("input") or {}, cwd)
                elif d.get("type") == "user" and isinstance(m.get("content"), list):
                    for b in m["content"]:
                        if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                            continue
                        name, inp, cwd0 = tool_uses.get(b.get("tool_use_id"), ("?", {}, cwd))
                        chars, image = result_chars(b.get("content"))
                        key = cause_key(name, inp, cwd0)
                        results.append((api_calls, key, chars, image))
                        if key[0] == "Read" and not (inp.get("offset") or inp.get("limit")):
                            reads[(sess, key[1])] += 1
                            if reads[(sess, key[1])] > 1:
                                reread_waste[key[1]] += est_tokens(chars)
                        if est_tokens(chars) >= 5000:
                            big.append((est_tokens(chars), key))
        if sess:
            sessions.add(sess)
        for idx, key, chars, image in results:
            c = causes[key]
            c["chars"] += chars
            c["calls"] += 1
            c["images"] += 1 if image else 0
            c["carry"] += est_tokens(chars) * max(0, api_calls - idx)  # re-sent (from cache) on every later call
    totals = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "calls": 0}
    for u, is_sub, sess in usage_by_msg.values():
        t = (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
        per_session[sess]["tokens"] += t + (u.get("output_tokens") or 0)
        totals["input"] += u.get("input_tokens") or 0
        totals["cache_write"] += u.get("cache_creation_input_tokens") or 0
        totals["cache_read"] += u.get("cache_read_input_tokens") or 0
        totals["output"] += u.get("output_tokens") or 0
        totals["calls"] += 1
        if is_sub:
            sub_tokens += t + (u.get("output_tokens") or 0)
    for s, v in per_session.items():
        v["title"] = titles.get(s) or (s or "?")[:8]
    return {"sessions": len(sessions), "files": len(files), "totals": totals, "subagent_tokens": sub_tokens,
            "causes": causes, "reread_waste": reread_waste, "big": sorted(big, reverse=True),
            "per_session": dict(per_session)}


def weight(v):
    """Rough cost in input-token equivalents: written to cache once (1.25x), then re-read on later calls (0.1x)."""
    return est_tokens(v["chars"]) * 1.25 + v["carry"] * 0.1


def recommendations(a):
    recs = []
    causes = a["causes"]
    lock = sum(est_tokens(v["chars"]) for k, v in causes.items() if k[0] == "Read" and os.path.basename(k[1]).lower() in LOCKFILES)
    if lock:
        recs.append(("Lockfiles read whole: ~%s tokens. The read guard now blocks these." % human(lock)))
    mini = sum(est_tokens(v["chars"]) for k, v in causes.items() if k[0] == "Read" and MINIFIED_RE.search(k[1]))
    if mini:
        recs.append("Minified / source-map files read: ~%s tokens. The read guard now blocks these." % human(mini))
    rr = sum(a["reread_waste"].values())
    if rr:
        top = sorted(a["reread_waste"].items(), key=lambda x: -x[1])[:3]
        recs.append("Same files read again in full in one session: ~%s tokens (top: %s). Tip: ask Claude to Grep or to "
                    "read only the part it needs; list key files in CLAUDE.md so it does not re-explore them."
                    % (human(rr), ", ".join("%s (%s)" % (os.path.basename(p), human(t)) for p, t in top)))
    noisy = sorted(((est_tokens(v["chars"]), k) for k, v in causes.items()
                    if k[0] in ("Bash", "PowerShell") and NOISY_RE.search(k[1])), reverse=True)[:3]
    if noisy and noisy[0][0] > 2000:
        recs.append("Noisy command output: %s. Output squeezing now cuts these to the errors plus the tail, with the full "
                    "log saved to disk." % ", ".join("`%s` ~%s" % (k[1], human(t)) for t, k in noisy))
    img = sum(v["images"] for v in causes.values())
    if img >= 10:
        recs.append("%d screenshots/images in tool results (~%s tokens). Prefer reading page text or the accessibility tree "
                    "over screenshots when you only need text." % (img, human(img * 1600)))
    tot = a["totals"]
    total_all = tot["input"] + tot["cache_write"] + tot["cache_read"] + tot["output"]
    if total_all and a["subagent_tokens"] / total_all > 0.3:
        recs.append("Subagents used %d%% of all tokens. Each one starts cold and re-reads context; only spawn them for "
                    "wide searches, and give them precise prompts." % (100 * a["subagent_tokens"] / total_all))
    if total_all and tot["cache_read"] / total_all > 0.85:
        longest = max(a["per_session"].values(), key=lambda v: v["calls"], default=None)
        recs.append("%d%% of your input tokens are the same long conversations re-read on every call%s. This is usually "
                    "the biggest lever: start a new session (or /clear) when you switch to an unrelated task, and use "
                    "/compact in long ones. Every tool result kept in context is paid again on each later call."
                    % (100 * tot["cache_read"] / total_all,
                       " (longest: \"%s\", %d calls)" % (longest["title"][:40], longest["calls"]) if longest else ""))
    mcp_docs = sorted(((v["calls"], k[1]) for k, v in causes.items() if k[0] == "MCP" and v["calls"] >= 3
                       and est_tokens(v["chars"]) / v["calls"] > 3000), reverse=True)[:2]
    for n, name in mcp_docs:
        recs.append("%s returned large results %d times. If it is reference text, it only needs to be fetched once per session."
                    % (name, n))
    return recs


def cmd_report(argv):
    days = 30
    if "--days" in argv:
        days = float(argv[argv.index("--days") + 1])
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    files = transcript_files(root, days, "--all" in argv)
    if not files:
        print("token-doctor: no Claude Code sessions found for %s in the last %g days%s."
              % ("any project" if "--all" in argv else root, days, "" if "--all" in argv else " (try --all)"))
        return 0
    a = analyze(files)
    if "--json" in argv:
        out = dict(a)
        out["causes"] = [{"tool": k[0], "target": k[1], "tokens": est_tokens(v["chars"]), "calls": v["calls"],
                          "cache_reread_tokens": v["carry"]} for k, v in a["causes"].items()]
        out["reread_waste"] = dict(a["reread_waste"])
        out["big"] = [{"tokens": t, "tool": k[0], "target": k[1]} for t, k in a["big"][:20]]
        out["recommendations"] = recommendations(a)
        print(json.dumps(out, indent=2))
        return 0
    t = a["totals"]
    total_in = t["input"] + t["cache_write"] + t["cache_read"]
    print("token-doctor report: %d session(s), last %g days, %s\n" % (a["sessions"], days, "all projects" if "--all" in argv else root))
    print("Tokens (exact, from the API usage records):")
    print("  input   %8s   (new %s · cache writes %s · cache re-reads %s)" % (human(total_in), human(t["input"]), human(t["cache_write"]), human(t["cache_read"])))
    print("  output  %8s   over %d API calls" % (human(t["output"]), t["calls"]))
    if a["subagent_tokens"]:
        print("  subagents %6s   (%d%% of everything)" % (human(a["subagent_tokens"]), 100 * a["subagent_tokens"] / max(1, total_in + t["output"])))
    sessions = sorted(a["per_session"].values(), key=lambda v: -v["tokens"])[:5]
    if sessions:
        print("\nMost expensive sessions:")
        for v in sessions:
            print("  %8s  %5d calls  %s  (%s)" % (human(v["tokens"]), v["calls"], v["title"][:50], v["project"][-30:]))
    print("\nWhat filled the context, ranked by real cost (sizes estimated at ~4 characters per token):")
    rows = sorted(a["causes"].items(), key=lambda kv: -weight(kv[1]))[:15]
    w = min(50, max([len("%s %s" % k) for k, _ in rows] + [10]))
    print("  %-*s %8s %6s %13s %10s" % (w, "cause", "added", "calls", "re-read later", "≈ cost"))
    for k, v in rows:
        label = ("%s %s" % k).strip()
        if len(label) > w:
            label = "…" + label[-(w - 1):]
        print("  %-*s %8s %6d %13s %10s" % (w, label, human(est_tokens(v["chars"])), v["calls"], human(v["carry"]), human(weight(v))))
    print("  (a tool result stays in the conversation: every later call re-reads it from cache at ~10% of the price.\n"
          "   \"≈ cost\" combines both, in input-token equivalents.)")
    if a["big"]:
        print("\nBiggest single tool results:")
        for tok, k in a["big"][:5]:
            print("  ~%-7s %s %s" % (human(tok), k[0], k[1]))
    recs = recommendations(a)
    print("\nDiagnosis:")
    for r in recs or ["Nothing stands out. Your sessions look lean."]:
        print("  • " + r)
    s = savings()
    if s["events"]:
        print("\nSaved by token-doctor so far: ~%s tokens (%d squeezed outputs, %d blocked reads)."
              % (human(s["saved"]), s["squeezed"], s["blocked"]))
    return 0


def savings():
    s = {"saved": 0, "events": 0, "squeezed": 0, "blocked": 0}
    path = os.path.join(data_dir(), "stats.jsonl")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                s["saved"] += e.get("saved", 0)
                s["events"] += 1
                s["squeezed"] += e.get("event") == "bash-squeezed"
                s["blocked"] += e.get("event") == "read-blocked"
    return s


def cmd_stats():
    s = savings()
    print("token-doctor has saved ~%s tokens: %d squeezed command outputs, %d blocked reads." % (human(s["saved"]), s["squeezed"], s["blocked"]))
    print("Full logs of squeezed outputs: %s" % os.path.join(data_dir(), "logs"))
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "report"
    try:
        if cmd == "post-bash":
            return cmd_post_bash()
        if cmd == "guard-read":
            return cmd_guard_read()
    except Exception:  # hooks must never break Claude Code
        return 0
    if cmd == "report":
        return cmd_report(argv[2:])
    if cmd == "stats":
        return cmd_stats()
    print(__doc__)
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    sys.exit(main(sys.argv))
