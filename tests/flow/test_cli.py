from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from flow.backend import LocalFlowBackend
from flow.cli import main
from flow.helpers import parse_create_spec
from tui.app import FlowTUI
from tui.contracts import FlowBackend, FlowBackendError


class FlowCLITestCase(unittest.TestCase):
    def test_parse_create_spec_requires_hash_id_and_title(self) -> None:
        self.assertEqual(parse_create_spec(["#42 Fix login bug"]), ("42", "Fix login bug"))
        self.assertEqual(parse_create_spec(["#42", "Fix", "login"]), ("42", "Fix login"))
        self.assertEqual(parse_create_spec(["#FLOW-7", "Add CLI"]), ("FLOW-7", "Add CLI"))
        for bad in (
            [],
            ["Fix login bug"],
            ["#42"],
            ["#   title"],
            ["#../escape title"],
            ["#a/b title"],
            ["#."],
        ):
            with self.assertRaises(FlowBackendError):
                parse_create_spec(bad)

    def test_init_create_list_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo"
            root.mkdir()
            # Unrelated README should never appear in flow list
            (root / "README.md").write_text("# Not an issue\n", encoding="utf-8")

            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main(["list", str(root)]), 1)
            self.assertIn(".flow directory not found", err.getvalue())

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["init", str(root)]), 0)
            self.assertTrue((root / ".flow").is_dir())
            self.assertTrue((root / ".flow" / "issues").is_dir())
            cfg_path = root / ".flow" / "config"
            self.assertTrue(cfg_path.is_file())
            self.assertIn('name = "demo"', cfg_path.read_text(encoding="utf-8"))

            # Re-init does not overwrite existing config
            cfg_path.write_text(
                '[project]\nname = "Custom"\nrepo_url = "https://github.com/org/repo"\nauthor = "Ada"\n',
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["init", str(root)]), 0)
            self.assertIn("already initialized", out.getvalue())
            self.assertIn('name = "Custom"', cfg_path.read_text(encoding="utf-8"))

            with chdir(root):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["list"]), 0)
                self.assertIn("No issues yet.", out.getvalue())

                # Missing #id fails
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(main(["create", "Missing id"]), 1)
                self.assertIn("Issue ID is required", err.getvalue())

                # Both single-arg quoted and split args work
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["create", "#10 First: issue"]), 0)
                self.assertIn("Created issue #10: First: issue", out.getvalue())

                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["create", "#2", "Second", "issue"]), 0)
                self.assertIn("Created issue #2: Second issue", out.getvalue())

                # Duplicate ID fails
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(main(["create", "#2 Duplicate"]), 1)
                self.assertIn("already exists", err.getvalue())

                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["list"]), 0)
                lines = out.getvalue().splitlines()
                self.assertEqual(len(lines), 3)
                self.assertIn("2", lines[1])
                self.assertIn("Second issue", lines[1])
                self.assertIn("10", lines[2])
                self.assertIn("First: issue", lines[2])
                self.assertNotIn("README", out.getvalue())

    def test_launch_tui_validates_flow_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main([str(root)]), 1)
            self.assertIn(".flow directory not found", err.getvalue())

            main(["init", str(root)])
            launched: list[Path] = []

            def fake_run(self_app: FlowTUI) -> None:
                launched.append(self_app.backend.root)

            with patch.object(FlowTUI, "run", fake_run):
                self.assertEqual(main([str(root)]), 0)
                with chdir(root):
                    self.assertEqual(main(["."]), 0)
            self.assertEqual(launched, [root.resolve(), root.resolve()])

    def test_local_backend_round_trip_and_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            main(["init", str(root)])
            (root / ".flow" / "config").write_text(
                '[project]\nname = "Flow"\nrepo_url = "https://github.com/u/r"\nauthor = "Me"\n',
                encoding="utf-8",
            )
            with chdir(root):
                self.assertEqual(main(["create", "#7 Check: edge cases"]), 0)
            backend = LocalFlowBackend(root)
            self.assertIsInstance(backend, FlowBackend)

            snap = backend.load_project()
            self.assertEqual(snap.config.project, "Flow")
            self.assertEqual(snap.config.author, "Me")
            self.assertEqual(snap.config.repo_url, "https://github.com/u/r")
            self.assertEqual(len(snap.issues), 1)
            issue = snap.issues[0]
            self.assertEqual(issue.id, "7")
            self.assertEqual(issue.title, "Check: edge cases")
            self.assertEqual(issue.state, "open")
            self.assertEqual(issue.priority, "p2")
            self.assertEqual(issue.type, "feature")

            detail = backend.load_issue("7")
            self.assertIn("## Overview", detail.markdown)
            self.assertNotIn("---", detail.markdown)

            updated = backend.update_issue(
                "7",
                {"state": "in-progress", "priority": "p0", "due": date(2027, 2, 1)},
            )
            self.assertEqual(updated.state, "in-progress")
            self.assertEqual(updated.priority, "p0")
            self.assertEqual(updated.due, date(2027, 2, 1))
            self.assertEqual(updated.updated, date.today())

            reloaded = backend.load_issue("7")
            self.assertEqual(reloaded.summary, updated)
            self.assertEqual(reloaded.markdown, detail.markdown)

            with self.assertRaises(FlowBackendError):
                backend.update_issue("7", {"link": "https://example.com"})
            with self.assertRaises(FlowBackendError):
                backend.load_issue("999")

    def test_existing_repo_config_without_name_defaults_to_dir_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "my_repo"
            (root / ".flow").mkdir(parents=True)
            (root / ".flow" / "config").write_text(
                '[project]\nrepo_url = ""\nauthor=""\n',
                encoding="utf-8",
            )
            snap = LocalFlowBackend(root).load_project()
            self.assertEqual(snap.config.project, "my_repo")
            self.assertEqual(snap.config.author, "")
            self.assertEqual(snap.config.repo_url, "")
            self.assertEqual(snap.issues, ())

    def test_local_backend_edit_issue_with_editor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            main(["init", str(root)])
            with chdir(root):
                main(["create", "#1 Editable"])
            backend = LocalFlowBackend(root)
            script = Path(tmp) / "ed.py"
            script.write_text(
                "import sys\nfrom pathlib import Path\n"
                "p = Path(sys.argv[1])\n"
                "p.write_text(p.read_text(encoding='utf-8') + '\\nEdited line.\\n', encoding='utf-8')\n",
                encoding="utf-8",
            )
            import shlex, sys
            editor = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
            with patch.dict(os.environ, {"VISUAL": editor, "EDITOR": ""}):
                backend.edit_issue("1")
            self.assertIn("Edited line.", backend.load_issue("1").markdown)


if __name__ == "__main__":
    unittest.main()
