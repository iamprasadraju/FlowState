from __future__ import annotations

import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from flow.cli import main
from flow.config import load_flow_config, normalize_repo_url
from flow.sync import FLOW_STATE_REF
from tui.contracts import FlowBackendError


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_git_repo(path: Path, *, remote: Path | None = None) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Ada Lovelace")
    _git(path, "config", "user.email", "ada@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "initial commit")
    if remote is not None:
        _git(path, "remote", "add", "origin", str(remote))


class FlowConfigAndSyncTestCase(unittest.TestCase):
    def test_normalize_repo_url(self) -> None:
        self.assertEqual(
            normalize_repo_url("git@github.com:org/repo.git"),
            "https://github.com/org/repo",
        )
        self.assertEqual(
            normalize_repo_url("ssh://git@github.com/org/repo.git/"),
            "https://github.com/org/repo",
        )
        self.assertEqual(
            normalize_repo_url("https://github.com/org/repo.git"),
            "https://github.com/org/repo",
        )
        self.assertEqual(
            normalize_repo_url("https://github.com/org/repo/"),
            "https://github.com/org/repo",
        )
        self.assertEqual(normalize_repo_url("   "), "")

    def test_config_cli_commands_and_defaults_in_create(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            self.assertEqual(main(["init", str(root)]), 0)

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["config", "path", str(root)]), 0)
            self.assertEqual(Path(out.getvalue().strip()), (root / ".flow" / "config").resolve())

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["config", "show", str(root)]), 0)
            self.assertIn("[project]", out.getvalue())
            self.assertIn("[defaults]", out.getvalue())

            # Set via shorthand and dotted keys
            self.assertEqual(main(["config", "set", "repo_url", "https://github.com/u/r/", str(root)]), 0)
            self.assertEqual(main(["config", "set", "defaults.priority", "p1", str(root)]), 0)
            self.assertEqual(main(["config", "set", "defaults.type", "fix", str(root)]), 0)
            self.assertEqual(main(["config", "set", "defaults.state", "in-review", str(root)]), 0)

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["config", "get", "project.repo_url", str(root)]), 0)
            self.assertEqual(out.getvalue().strip(), "https://github.com/u/r")

            # Validation rejects invalid URL and unknown keys without corrupting config
            before = (root / ".flow" / "config").read_text(encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main(["config", "set", "repo_url", "ftp://bad", str(root)]), 1)
            self.assertIn("http:// or https://", err.getvalue())
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main(["config", "set", "bogus.key", "x", str(root)]), 1)
            self.assertIn("Unknown config key", err.getvalue())
            self.assertEqual((root / ".flow" / "config").read_text(encoding="utf-8"), before)

            # flow create consumes [defaults]
            with chdir(root):
                self.assertEqual(main(["create", "#5 Use defaults"]), 0)
            issue_text = (root / ".flow" / "issues" / "5.md").read_text(encoding="utf-8")
            self.assertIn("state: in-review", issue_text)
            self.assertIn("priority: p1", issue_text)
            self.assertIn("type: fix", issue_text)

            # unset resets back to default
            self.assertEqual(main(["config", "unset", "defaults.priority", str(root)]), 0)
            self.assertEqual(load_flow_config(root).defaults.priority, "p2")

    def test_config_validation_errors_and_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            main(["init", str(root)])
            cfg = root / ".flow" / "config"

            cfg.write_text("[project\nbroken", encoding="utf-8")
            with self.assertRaises(FlowBackendError):
                load_flow_config(root)

            cfg.write_text("[project]\nrepo_url = 123\n", encoding="utf-8")
            with self.assertRaises(FlowBackendError):
                load_flow_config(root)

            # flow config edit validates after editing
            bad_editor = Path(tmp) / "bad_ed.py"
            bad_editor.write_text(
                "import sys\nfrom pathlib import Path\n"
                "Path(sys.argv[1]).write_text('[project\\nbroken', encoding='utf-8')\n",
                encoding="utf-8",
            )
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(bad_editor))}"
            with patch.dict(os.environ, {"VISUAL": cmd, "EDITOR": ""}):
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(main(["config", "edit", str(root)]), 1)
                self.assertIn("Could not read config", err.getvalue())

            good_editor = Path(tmp) / "good_ed.py"
            good_editor.write_text(
                "import sys\nfrom pathlib import Path\n"
                "Path(sys.argv[1]).write_text('[project]\\nname = \"Edited\"\\n', encoding='utf-8')\n",
                encoding="utf-8",
            )
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(good_editor))}"
            with patch.dict(os.environ, {"VISUAL": cmd, "EDITOR": ""}):
                self.assertEqual(main(["config", "edit", str(root)]), 0)
            self.assertEqual(load_flow_config(root).project.project, "Edited")

    def test_init_detects_git_defaults_and_adds_local_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_git_repo(root)
            _git(root, "remote", "add", "origin", "git@github.com:acme/widget.git")

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["init", str(root)]), 0)
            self.assertIn(".git/info/exclude", out.getvalue())

            cfg = load_flow_config(root)
            self.assertEqual(cfg.project.repo_url, "https://github.com/acme/widget")
            self.assertEqual(cfg.project.author, "Ada Lovelace")
            self.assertFalse((root / ".gitignore").exists())
            self.assertIn("/.flow/", (root / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
            self.assertEqual(_git(root, "status", "--porcelain"), "")

    def test_hidden_ref_push_and_pull_round_trip_without_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            remote = Path(tmp) / "remote.git"
            _git(Path(tmp), "init", "--bare", str(remote))
            repo1 = Path(tmp) / "repo1"
            _init_git_repo(repo1, remote=remote)
            _git(repo1, "push", "-u", "origin", "main")
            main_sha = _git(repo1, "rev-parse", "main")

            # Pull before any push fails cleanly
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main(["pull", str(repo1)]), 1)
            self.assertIn("No Flow state found", err.getvalue())

            # First snapshot push
            main(["init", str(repo1)])
            with chdir(repo1):
                main(["create", "#1 First task"])
                main(["create", "#2 Second task"])
            self.assertEqual(main(["push", str(repo1)]), 0)

            # Second snapshot push after deleting #1 and adding #3
            (repo1 / ".flow" / "issues" / "1.md").unlink()
            with chdir(repo1):
                main(["create", "#3 Third task"])
            self.assertEqual(main(["push", str(repo1)]), 0)

            # Main history untouched, zero flow branches, exactly 1 commit in refs/flow/state
            self.assertEqual(_git(repo1, "rev-parse", "main"), main_sha)
            self.assertEqual(_git(repo1, "status", "--porcelain"), "")
            self.assertEqual(_git(remote, "for-each-ref", "--format=%(refname)", "refs/heads"), "refs/heads/main")
            self.assertEqual(_git(remote, "rev-list", "--count", FLOW_STATE_REF), "1")

            # Fresh clone pulls .flow without touching main or .gitignore
            repo2 = Path(tmp) / "repo2"
            _git(Path(tmp), "clone", str(remote), str(repo2))
            self.assertFalse((repo2 / ".flow").exists())
            self.assertEqual(main(["pull", str(repo2)]), 0)
            self.assertFalse((repo2 / ".flow" / "issues" / "1.md").exists())
            self.assertTrue((repo2 / ".flow" / "issues" / "2.md").is_file())
            self.assertTrue((repo2 / ".flow" / "issues" / "3.md").is_file())
            self.assertIn("/.flow/", (repo2 / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
            self.assertEqual(_git(repo2, "status", "--porcelain"), "")
            self.assertEqual(_git(repo2, "rev-parse", "main"), main_sha)


if __name__ == "__main__":
    unittest.main()
