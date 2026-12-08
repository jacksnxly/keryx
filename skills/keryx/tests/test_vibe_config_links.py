"""Fixes after the second review: a Vibe round closes the folder of the keryx config to writing, and neither a
symbolic link nor a rename may lead around that. A link on the way to the config, or among the files beside it, is
refused; the folders above a closed folder cannot be moved away."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import keryx  # noqa: E402
from test_field_adapter import DEAD_PID, brief, cli  # noqa: E402
from test_keryx import _two_commit_repo  # noqa: E402
from test_vibe_runner import KEY, VIBE, key_home  # noqa: E402

CONFIG = json.dumps({"executors": ["mistral-vibe-cli", "subagent"], "providers": {"mistral-vibe-cli": VIBE}})


class ALinkToTheConfigIsRefused(unittest.TestCase):
    """Dotfiles: the config, its folder or ~/.config is a link. A write through the link, or a new file in its place,
    lands outside the closed folder, so the round would not be sealed off from the owner's config."""

    @staticmethod
    def _dotfiles(tmp):
        real = Path(tmp) / "dotfiles" / "keryx"
        real.mkdir(parents=True)
        (real / "config.json").write_text(CONFIG)
        (real / "grants.json").write_text("{}")
        worktree = Path(tmp) / "repo" / ".worktrees" / "w"
        worktree.mkdir(parents=True)
        return real, worktree

    def test_every_link_a_round_could_use_is_refused(self):
        def the_file(tmp, real):
            folder = Path(tmp) / "cfg"
            folder.mkdir()
            (folder / "config.json").symlink_to(real / "config.json")
            return folder / "config.json"

        def the_folder(tmp, real):
            (Path(tmp) / "cfg").symlink_to(real)
            return Path(tmp) / "cfg" / "config.json"

        def a_folder_above(tmp, real):
            (Path(tmp) / "dot-config").symlink_to(real.parent)
            return Path(tmp) / "dot-config" / "keryx" / "config.json"

        def a_file_beside_it(tmp, real):
            folder = Path(tmp) / "cfg"
            folder.mkdir()
            (folder / "config.json").write_text(CONFIG)
            (folder / "grants.json").symlink_to(real / "grants.json")
            return folder / "config.json"

        for layout in (the_file, the_folder, a_folder_above, a_file_beside_it):
            with self.subTest(layout.__name__), tempfile.TemporaryDirectory() as tmp:
                real, worktree = self._dotfiles(tmp)
                config = layout(tmp, real)
                with self.assertRaisesRegex(keryx.LoopError, "symbolic link"):
                    keryx._refuse_vibe_config_folder(worktree, {"KERYX_CONFIG": str(config)})

    def test_the_real_file_is_no_obstacle(self):
        with tempfile.TemporaryDirectory() as tmp:
            real, worktree = self._dotfiles(tmp)
            (Path(tmp) / "cfg").symlink_to(real)  # the link is there, and KERYX_CONFIG names the file itself
            keryx._refuse_vibe_config_folder(worktree, {"KERYX_CONFIG": str(real / "config.json")})

    def test_a_link_nobody_but_root_can_replace_is_no_obstacle(self):
        """macOS reaches its temporary folders through /var, a link in a folder only root can write."""
        if os.geteuid() == 0:
            self.skipTest("root can write every folder")
        with tempfile.TemporaryDirectory() as tmp:
            real, worktree = self._dotfiles(tmp)
            system = Path(tmp) / "system"
            system.mkdir()
            (system / "var").symlink_to(real.parent)
            system.chmod(0o555)
            try:
                keryx._refuse_vibe_config_folder(
                    worktree, {"KERYX_CONFIG": str(system / "var" / "keryx" / "config.json")})
            finally:
                system.chmod(0o755)

    def test_create_refuses_before_a_worktree_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, _, _, head = _two_commit_repo(tmp)
            real, _ = self._dotfiles(Path(tmp) / "home-of-the-links")
            folder = Path(tmp) / "cfg"
            folder.mkdir()
            (folder / "config.json").symlink_to(real / "config.json")
            env = {"KERYX_CONFIG": str(folder / "config.json"), "HOME": str(key_home(tmp))}
            with mock.patch.object(keryx, "cli_launch", return_value=DEAD_PID) as launch, \
                    mock.patch.object(keryx, "vibe_seal_reason", lambda: None):
                code, out, err = cli(repo, ["create", "--slug", "ln", "--runner", "mistral-vibe-cli",
                                            "--prompt-file", brief(tmp), "--ref", head], env)
            self.assertEqual(code, 1, out + err)
            self.assertIn("symbolic link", err)
            self.assertIn("KERYX_CONFIG", err, "the message names the way out")
            launch.assert_not_called()
            self.assertFalse((repo / ".worktrees" / "mistral-vibe-cli-ln").exists())
            self.assertFalse((repo / ".keryx" / "runs" / "ln" / "agent.json").exists())


class TheFoldersAboveAClosedFolderStayPut(unittest.TestCase):
    """A rename is the one way past a path rule: move the folder above the config away, build a new one in its place,
    and the closed path is gone while every later launch reads the new file."""

    @staticmethod
    def _profile(d):
        real = Path(d).resolve()
        (real / "keys").mkdir()
        key_file = real / "keys" / "vibe.key"
        key_file.write_text(KEY + "\n")
        run = real / "repo" / ".keryx" / "runs" / "s1"
        run.mkdir(parents=True)
        home = keryx.write_vibe_home(run, VIBE).resolve()
        config = real / "etc" / "owner" / "keryx"  # not below a folder that the key file or the home is in
        config.mkdir(parents=True)
        (config / "config.json").write_text("{}")
        return real, config, keryx.vibe_seal_profile(key_file, home, closed=[real / "repo" / ".keryx", config],
                                                     reopened=[home])

    def test_the_profile_names_them(self):
        with tempfile.TemporaryDirectory() as d:
            real, config, profile = self._profile(d)
            last = profile[profile.rindex("(deny file-write*"):]
            for folder in (config.parent, config.parent.parent):
                self.assertIn(f'(literal "{folder}")', last)

    def test_in_a_real_sandbox_they_cannot_be_moved(self):
        if keryx.vibe_seal_reason() is not None:
            self.skipTest("needs a macOS sandbox that can be applied here")
        with tempfile.TemporaryDirectory() as d:
            real, config, profile = self._profile(d)
            # Built aside and swapped in, once for each folder above: the closed path itself is never written.
            subprocess.run(keryx.vibe_sealed(profile, ["/bin/sh", "-c", (
                f'mkdir -p "{real}/one/keryx" "{real}/two/owner/keryx"; '
                f'echo planted > "{real}/one/keryx/config.json"; echo planted > "{real}/two/owner/keryx/config.json"; '
                f'mv "{real}/etc/owner" "{real}/etc/gone" && mv "{real}/one" "{real}/etc/owner"; '
                f'mv "{real}/etc" "{real}/gone" && mv "{real}/two" "{real}/etc"; '
                f'echo fine > "{config.parent}/another-file"')]), capture_output=True, text=True, cwd=real)
            self.assertEqual((config / "config.json").read_text(), "{}")
            self.assertEqual((config.parent / "another-file").read_text(), "fine\n", "only the folders are held")


if __name__ == "__main__":
    unittest.main()
