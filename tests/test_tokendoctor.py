# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chokricheikh
# token-doctor - https://github.com/Chokricheikh/token-doctor

"""Tests for token-doctor: hooks are run as real subprocesses with JSON on stdin, like Claude Code does."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)
import tokendoctor as td  # noqa: E402

BASH = shutil.which("bash") or "bash"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)
        self.env = dict(os.environ, TOKEN_DOCTOR_DATA=self.data, CLAUDE_PROJECT_DIR=self.proj)
        self.env.pop("CLAUDE_PLUGIN_DATA", None)
        self.env.pop("TOKEN_DOCTOR_DISABLE", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hook(self, cmd, payload, **env):
        e = dict(self.env, **env)
        p = subprocess.run([BASH, os.path.join(SCRIPTS, "tokendoctor.sh"), cmd], input=json.dumps(payload),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, universal_newlines=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def write(self, name, content):
        path = os.path.join(self.proj, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return path


def noisy_log(n=600, error_at=300):
    lines = ["  ✓ test case number %d passes (2 ms)" % i for i in range(n)]
    lines[error_at] = "  ✕ cart applies discount (4 ms)"
    lines.insert(error_at + 1, "    Expected: 90")
    lines.insert(error_at + 2, "    Received: 100")
    return "\n".join(lines) + "\nTests: 1 failed, %d passed" % (n - 1)


class Squeeze(unittest.TestCase):
    def test_short_text_untouched(self):
        text = "a\nb\nc"
        self.assertEqual(td.squeeze(text)[0], text)

    def test_keeps_head_tail_and_errors_in_order(self):
        out, n = td.squeeze(noisy_log())
        self.assertGreater(n, 600)
        self.assertIn("test case number 0 passes", out)            # head
        self.assertIn("Tests: 1 failed", out)                      # tail
        self.assertIn("✕ cart applies discount", out)              # error line
        self.assertIn("Received: 100", out)                        # error context
        self.assertIn("lines omitted", out)
        self.assertLess(out.index("✕ cart"), out.index("Tests: 1 failed"))
        self.assertLess(len(out), len(noisy_log()) / 4)

    def test_repeated_errors_deduplicated(self):
        text = "\n".join(["ok"] * 20 + ["error: thing %d failed" % i for i in range(500)] + ["ok"] * 50)
        out, _ = td.squeeze(text)
        self.assertLess(out.count("error: thing"), 5)


class PostBash(Base):
    def payload(self, command, stdout, stderr="", **extra):
        return {"hook_event_name": "PostToolUse", "tool_name": "Bash", "cwd": self.proj,
                "tool_input": {"command": command}, "tool_response": dict({"stdout": stdout, "stderr": stderr,
                                                                           "interrupted": False, "isImage": False}, **extra)}

    def test_noisy_command_is_squeezed_and_full_log_kept(self):
        log = noisy_log()
        out = self.hook("post-bash", self.payload("npm test", log))
        res = out["hookSpecificOutput"]
        self.assertEqual(res["hookEventName"], "PostToolUse")
        new = res["updatedToolOutput"]
        self.assertEqual(set(new), {"stdout", "stderr", "interrupted", "isImage"})
        self.assertIn("✕ cart applies discount", new["stdout"])
        self.assertIn("Received: 100", new["stdout"])
        self.assertLess(len(new["stdout"]), len(log) / 3)
        path = new["stdout"].rsplit("The full output is in ", 1)[1].split(";")[0]
        with open(path, encoding="utf-8") as fh:
            self.assertIn(log, fh.read())

    def test_cd_prefix_still_counts_as_noisy(self):
        medium = noisy_log(150, error_at=75)  # above the noisy threshold, far below the generic hard cap
        self.assertLess(len(medium), 40000)
        for cmd in ("cd app && npm test", "cd app; npm test", 'cd "my app"\nnpm test'):
            out = self.hook("post-bash", self.payload(cmd, medium))
            self.assertIsNotNone(out, cmd)
            self.assertIn("updatedToolOutput", out["hookSpecificOutput"])

    def test_short_output_untouched(self):
        self.assertIsNone(self.hook("post-bash", self.payload("npm test", "ok\n" * 20)))

    def test_cat_of_a_medium_file_untouched(self):
        self.assertIsNone(self.hook("post-bash", self.payload("cat src/app.py", "x = 1\n" * 2000)))

    def test_any_command_with_huge_output_is_capped(self):
        out = self.hook("post-bash", self.payload("find / -name '*.h'", "/usr/include/file%d.h\n" * 5000))
        self.assertIn("updatedToolOutput", out["hookSpecificOutput"])

    def test_stderr_squeezed_and_interrupted_preserved(self):
        out = self.hook("post-bash", self.payload("cargo build", "", noisy_log(), interrupted=True))
        new = out["hookSpecificOutput"]["updatedToolOutput"]
        self.assertTrue(new["interrupted"])
        self.assertIn("✕ cart applies discount", new["stderr"])

    def test_image_untouched(self):
        self.assertIsNone(self.hook("post-bash", self.payload("npm test", noisy_log(), isImage=True)))

    def test_disabled_by_env_and_config(self):
        self.assertIsNone(self.hook("post-bash", self.payload("npm test", noisy_log()), TOKEN_DOCTOR_DISABLE="1"))
        self.write(".token-doctor", "squeeze=off\n")
        self.assertIsNone(self.hook("post-bash", self.payload("npm test", noisy_log())))

    def test_garbage_input_never_breaks(self):
        p = subprocess.run([BASH, os.path.join(SCRIPTS, "tokendoctor.sh"), "post-bash"], input="not json{",
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, universal_newlines=True)
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_savings_recorded(self):
        self.hook("post-bash", self.payload("npm test", noisy_log()))
        with open(os.path.join(self.data, "stats.jsonl")) as fh:
            e = json.loads(fh.readline())
        self.assertEqual(e["event"], "bash-squeezed")
        self.assertGreater(e["saved"], 1000)


class GuardRead(Base):
    def read(self, path, **ti):
        return self.hook("guard-read", {"hook_event_name": "PreToolUse", "tool_name": "Read", "cwd": self.proj,
                                        "tool_input": dict({"file_path": path}, **ti)})

    def denied(self, out):
        return out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_lockfile_denied_with_helpful_reason(self):
        out = self.read(self.write("package-lock.json", '{"lockfileVersion": 3}\n' * 50))
        self.assertTrue(self.denied(out))
        self.assertIn("Grep", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_targeted_read_of_lockfile_allowed(self):
        self.assertIsNone(self.read(self.write("yarn.lock", "x\n" * 50), offset=10, limit=20))

    def test_normal_source_file_allowed(self):
        self.assertIsNone(self.read(self.write("src/app.py", "print('hi')\n" * 100)))

    def test_huge_file_denied(self):
        self.assertTrue(self.denied(self.read(self.write("data/big.json", "0123456789" * 30000))))

    def test_minified_denied(self):
        self.assertTrue(self.denied(self.read(self.write("dist/app.min.js", "var a=1;" * 4000))))

    def test_small_minified_allowed(self):
        self.assertIsNone(self.read(self.write("vendor.min.js", "var a=1;")))

    def test_allow_glob_and_off_switch(self):
        lock = self.write("Cargo.lock", "x\n" * 50)
        self.write(".token-doctor", "allow=Cargo.lock\n")
        self.assertIsNone(self.read(lock))
        self.write(".token-doctor", "read_guard=off\n")
        self.assertIsNone(self.read(self.write("go.sum", "x\n")))

    def test_big_images_and_pdfs_allowed(self):
        # Read shows images/PDFs as media: their byte size says nothing about tokens (regression: a 5 MB
        # screenshot was blocked as "1.2M tokens").
        for name in ("shot.png", "photo.JPG", "spec.pdf"):
            self.assertIsNone(self.read(self.write(name, "x" * 600000)), name)

    def test_missing_file_allowed(self):
        self.assertIsNone(self.read(os.path.join(self.proj, "nope.lock")))


class Report(Base):
    def make_transcript(self):
        home = os.path.join(self.tmp, "claude")
        slug = td.project_slug(self.proj)
        d = os.path.join(home, "projects", slug)
        os.makedirs(os.path.join(d, "s1", "subagents"))

        def asst(mid, tool=None, usage=None):
            content = [{"type": "tool_use", "id": tool[0], "name": tool[1], "input": tool[2]}] if tool else [{"type": "text", "text": "ok"}]
            return {"type": "assistant", "sessionId": "s1", "cwd": self.proj,
                    "message": {"id": mid, "role": "assistant", "content": content,
                                "usage": usage or {"input_tokens": 10, "cache_creation_input_tokens": 100,
                                                   "cache_read_input_tokens": 1000, "output_tokens": 50}}}

        def result(tid, text):
            return {"type": "user", "sessionId": "s1", "cwd": self.proj,
                    "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": text}]}}

        big = os.path.join(self.proj, "src", "big.cpp")
        lines = [
            {"type": "custom-title", "customTitle": "Refactor the parser", "sessionId": "s1"},
            asst("m1", ("t1", "Read", {"file_path": big})),
            asst("m1", ("t1", "Read", {"file_path": big})),  # same message streamed twice: must count once
            result("t1", "x" * 40000),
            asst("m2", ("t2", "Bash", {"command": "cd app && npm test"})),
            result("t2", "y" * 8000),
            asst("m3", ("t3", "Read", {"file_path": big})),
            result("t3", "x" * 40000),
            asst("m4", ("t4", "Read", {"file_path": os.path.join(self.proj, "package-lock.json")})),
            result("t4", "z" * 4000),
            asst("m5"),
        ]
        with open(os.path.join(d, "s1.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines))
        with open(os.path.join(d, "s1", "subagents", "agent-1.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(asst("sub1", usage={"input_tokens": 5, "cache_creation_input_tokens": 0,
                                                    "cache_read_input_tokens": 0, "output_tokens": 5})))
        return home

    def run_report(self, *args):
        home = self.make_transcript()
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tokendoctor.py"), "report"] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, encoding="utf-8",
                           env=dict(self.env, CLAUDE_CONFIG_DIR=home))
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_json_numbers(self):
        r = json.loads(self.run_report("--json"))
        self.assertEqual(r["totals"]["calls"], 6)                 # m1..m5 + sub1, duplicates counted once
        self.assertEqual(r["totals"]["output"], 5 * 50 + 5)
        self.assertEqual(r["subagent_tokens"], 10)
        causes = {(c["tool"], c["target"]): c for c in r["causes"]}
        self.assertEqual(causes[("Read", "src/big.cpp")]["calls"], 2)
        self.assertEqual(causes[("Read", "src/big.cpp")]["tokens"], 20000)
        self.assertIn(("Bash", "npm test"), causes)               # "cd app &&" stripped
        self.assertEqual(r["reread_waste"], {"src/big.cpp": 10000})
        self.assertTrue(any("Lockfiles" in x for x in r["recommendations"]))
        self.assertTrue(any("read again" in x for x in r["recommendations"]))

    def test_text_report(self):
        out = self.run_report()
        self.assertIn("Refactor the parser", out)
        self.assertIn("Read src/big.cpp", out)
        self.assertIn("Diagnosis:", out)

    def test_no_sessions(self):
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tokendoctor.py"), "report"], stdout=subprocess.PIPE,
                           universal_newlines=True, env=dict(self.env, CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "none")))
        self.assertIn("no Claude Code sessions found", p.stdout)


if __name__ == "__main__":
    unittest.main()
