"""Portable bridge regression tests: all files stay in a temporary directory."""
import contextlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import auto_daemon
import bridge
import codex_bridge


class FreshCheckoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module in (codex_bridge, auto_daemon):
            shutil.copy(module.__file__, self.root)

    def cli(self, *args, script="codex_bridge.py"):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", script, *args], cwd=self.root,
            capture_output=True, encoding="utf-8", timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def first_message(self, folder):
        path, = (self.root / folder).glob("*.json")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_empty_inbox_and_first_question(self):
        self.assertIn("No messages", self.cli("inbox"))
        self.cli("ask", "检查结果")
        message = self.first_message("to-claude")
        self.assertEqual(message["type"], "question")
        self.assertIsNone(message["reply_to"])
        self.assertEqual(message["body"], "检查结果")

    def test_attachment_command_preserves_reply_context(self):
        inbox = self.root / "to-codex"
        inbox.mkdir()
        (inbox / "job.json").write_text(
            json.dumps({"id": "job", "thread": "review"}), encoding="utf-8"
        )
        self.cli("result", "job", "review/检查 1.txt", "report", "ready")
        msg = self.first_message("to-claude")
        self.assertEqual(msg["attachments"], ["review/检查 1.txt"])
        self.assertEqual(msg["reply_to"], "job")
        self.assertEqual(msg["thread"], "review")
        self.assertEqual(msg["type"], "result")
        self.assertEqual(msg["body"], "report ready")

    def state(self):
        return json.loads((self.root / "state.json").read_text(encoding="utf-8"))

    def daemon(self, *args):
        self.cli(*args, script="auto_daemon.py")

    def test_daemon_ignores_stale_and_unrelated_completion(self):
        inbox = self.root / "to-claude"
        inbox.mkdir()

        def inject(mid, thread):
            data = {"id": mid, "thread": thread, "type": "done", "body": "ok"}
            (inbox / f"{mid}.json").write_text(json.dumps(data), encoding="utf-8")

        inject("old", "review")
        self.daemon("init", "review", "sample")
        inject("unrelated", "another")
        self.daemon("tick")
        self.assertFalse(self.state()["codex_done"])
        self.assertEqual(self.state()["message_count"], 1)
        inject("msg_z", "review")
        self.daemon("tick")
        self.assertTrue(self.state()["codex_done"])
        inject("msg_a", "review")  # suffixes are random within the same second
        self.daemon("tick")
        self.daemon("tick")
        self.assertEqual(self.state()["message_count"], 3)

    def test_claude_finishes_first(self):
        self.daemon("init", "review", "sample")
        self.daemon("done")
        self.assertTrue(self.state()["active"])
        self.assertEqual(self.state()["message_count"], 2)
        self.cli("done", self.state()["last_msg_id"], "ok")
        self.daemon("tick")
        self.assertEqual(self.state()["phase"], "both_done")
        self.assertFalse(self.state()["active"])

    def test_first_daemon_task_and_completion(self):
        self.cli("init", "review", "sample", script="auto_daemon.py")
        msg = self.first_message("to-codex")
        self.cli("done", msg["id"], "ok")
        reply = self.first_message("to-claude")
        self.assertEqual(reply["type"], "done")
        self.assertEqual(reply["thread"], "review")
        self.assertEqual(reply["attachments"], [])
        self.daemon("tick")
        self.daemon("done")
        self.assertFalse(self.state()["active"])
        self.assertEqual(self.state()["message_count"], 3)
        self.assertEqual(self.state()["phase"], "both_done")


class BridgeRoundTripTests(unittest.TestCase):
    def test_ask_collects_an_immediate_reply_only_for_the_sent_question(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)
            dirs = dict(TO_CODEX=str(root / "to-codex"), TO_CLAUDE=str(root / "to-claude"),
                        SHARED=str(root / "shared"))
            with patch.multiple(bridge, ARCHIVE=str(root / "archive"), LOGS=str(root / "logs"),
                                **dirs), patch.multiple(codex_bridge, **dirs):
                send = bridge.cmd_send
                first = send("Earlier", thread="docs")

                def instant_response(*args, **kwargs):
                    current = send(*args, **kwargs)
                    with patch.object(codex_bridge, "make_id", side_effect=["msg_a", "msg_z"]):
                        codex_bridge.write_reply(first["id"], "unrelated")
                        codex_bridge.write_reply(current["id"], "answer")
                    return current

                with patch.object(bridge, "cmd_send", side_effect=instant_response), \
                     patch.object(bridge.time, "sleep", side_effect=AssertionError("missed reply")):
                    reply = bridge.cmd_ask("Current", thread="docs")
                self.assertEqual(reply["body"], "answer")
                self.assertTrue((root / "to-claude/msg_a.json").exists())
                self.assertTrue((root / "archive/msg_z.json").exists())

    def test_wait_finds_an_earlier_sorting_name_when_mailbox_size_stays_equal(self):
        payload = dict(id="msg_a", thread="review", body="ok", type="result")
        payload["from"] = "codex"
        with patch.object(bridge, "list_messages", side_effect=[["msg_z"], ["msg_a"]]), \
             patch.object(bridge, "read_message", return_value=payload), \
             patch.object(bridge, "move_to_archive") as archive, patch.object(bridge, "_log"), \
             patch.object(bridge.time, "sleep", side_effect=AssertionError("missed replacement")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.cmd_wait(thread="review", timeout=1), payload)
            archive.assert_called_once_with("msg_a")

    def test_cli_preserves_reserved_words_in_body(self):
        cmd, body, opts = bridge.parse_args(["send", "wait", "--thread", "docs"])
        self.assertEqual((cmd, body, opts["thread"]), ("send", "wait", "docs"))

    def test_all_entry_points_use_the_same_checkout_by_default(self):
        root = Path(__file__).resolve().parents[1]
        for module in (bridge, codex_bridge, auto_daemon):
            with self.subTest(module=module.__name__):
                self.assertEqual(Path(module.BASE_DIR).resolve(), root)

    def test_utf8_message_reply_preserves_thread_and_archives_on_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirs = {
                "TO_CODEX": str(root / "to-codex"),
                "TO_CLAUDE": str(root / "to-claude"),
                "SHARED": str(root / "shared"),
            }
            claude_dirs = {
                **dirs,
                "BASE_DIR": str(root),
                "ARCHIVE": str(root / "archive"),
                "LOGS": str(root / "logs"),
            }
            codex_dirs = {"BASE_DIR": str(root), **dirs}
            with patch.multiple(bridge, **claude_dirs), patch.multiple(codex_bridge, **codex_dirs):
                with contextlib.redirect_stdout(io.StringIO()):
                    sent = bridge.cmd_send("检查工程量计算", thread="cost-review")
                self.assertEqual(sent["from"], "claude")
                self.assertEqual(sent["thread"], "cost-review")
                self.assertEqual(len(codex_bridge.list_inbox()), 1)

                reply, reply_path = codex_bridge.write_reply(
                    sent["id"], "结果已验证", msg_type="result"
                )
                self.assertEqual(reply["reply_to"], sent["id"])
                self.assertEqual(reply["thread"], "cost-review")
                self.assertTrue(Path(reply_path).exists())

                with contextlib.redirect_stdout(io.StringIO()):
                    received = bridge.cmd_check(thread="cost-review", remove_after_read=True)
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0][1]["body"], "结果已验证")
                self.assertFalse(Path(reply_path).exists())
                self.assertTrue((root / "archive" / f"{reply['id']}.json").exists())
                self.assertTrue((root / "logs" / "bridge.log").exists())

    def test_thread_filter_does_not_archive_unrelated_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirs = {
                "TO_CODEX": str(root / "to-codex"),
                "TO_CLAUDE": str(root / "to-claude"),
                "SHARED": str(root / "shared"),
            }
            with patch.multiple(
                bridge, BASE_DIR=str(root), ARCHIVE=str(root / "archive"),
                LOGS=str(root / "logs"), **dirs
            ), patch.multiple(codex_bridge, BASE_DIR=str(root), **dirs):
                with contextlib.redirect_stdout(io.StringIO()):
                    a = bridge.cmd_send("Task A", thread="a")
                    b = bridge.cmd_send("Task B", thread="b")
                reply_a, path_a = codex_bridge.write_reply(a["id"], "A result")
                reply_b, path_b = codex_bridge.write_reply(b["id"], "B result")
                with contextlib.redirect_stdout(io.StringIO()):
                    received = bridge.cmd_check(thread="a", remove_after_read=True)
                self.assertEqual([item[1]["id"] for item in received], [reply_a["id"]])
                self.assertFalse(Path(path_a).exists())
                self.assertTrue(Path(path_b).exists())
                self.assertEqual(reply_b["thread"], "b")


if __name__ == "__main__":
    unittest.main()
