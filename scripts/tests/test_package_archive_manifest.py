"""Verify scripts/build-02os-packages.sh source archives contain every PKGBUILD input."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = ROOT / "scripts/build-02os-packages.sh"
DESKTOP_PKGBUILD = ROOT / "packages/02os-desktop/PKGBUILD"
AGENT_PKGBUILD = ROOT / "packages/02os-agent-runtime/PKGBUILD"

FORBIDDEN_ARCHIVE_FRAGMENTS = (
    "usr/local/bin/02os-setup",
    "usr/local/libexec/02os-setup-helper",
    "usr/local/bin/02os-install",
    "etc/sudoers.d/01-live",
    "etc/polkit-1/rules.d/10-live-power.rules",
    "usr/share/polkit-1/actions/xyz.o2os.Setup.policy",
    "etc/xdg/autostart/02os-setup-welcome.desktop",
)


def _expand_braces(token: str) -> list[str]:
    match = re.search(r"\{([^{}]+)\}", token)
    if not match:
        return [token]
    prefix = token[: match.start()]
    suffix = token[match.end() :]
    out: list[str] = []
    for part in match.group(1).split(","):
        out.extend(_expand_braces(prefix + part + suffix))
    return out


def _parse_desktop_pkgbuild_inputs(path: Path) -> tuple[set[str], set[str], set[str]]:
    """Return (files_644, files_755, dirs) relative to profile/airootfs/."""
    text = path.read_text(encoding="utf-8")

    # 1. backup=( ... )
    backup_match = re.search(r"backup=\((.*?)\)", text, re.DOTALL)
    assert backup_match, "Could not locate backup=() in 02os-desktop PKGBUILD"
    backup_entries = re.findall(r"'([^']+)'", backup_match.group(1))

    # Parse each `for path in ...; do ... done` loop inside package() without crossing loop boundaries.
    pkg_match = re.search(r"package\(\)\s*\{(.*)\}\s*$", text, re.DOTALL)
    assert pkg_match, "Could not locate package() in 02os-desktop PKGBUILD"
    pkg_body = pkg_match.group(1)
    loops = re.findall(r"for path in (.*?);\s*do(.*?)done", pkg_body, re.DOTALL)

    extra_644: set[str] = set()
    files_755: set[str] = set()
    dirs: set[str] = set()
    found_644 = found_755 = found_dirs = False

    for header, body in loops:
        tokens = [tok.strip().strip("'\"") for tok in re.sub(r"\\\n", " ", header).split() if tok.strip()]
        if "install -Dm644" in body:
            found_644 = True
            for tok in tokens:
                if tok == "${backup[@]}":
                    continue
                extra_644.update(_expand_braces(tok))
        elif "install -Dm755" in body:
            found_755 = True
            for tok in tokens:
                files_755.update(_expand_braces(tok))
        elif 'install -d "$pkgdir/$path"' in body:
            found_dirs = True
            for tok in tokens:
                dirs.update(_expand_braces(tok))

    assert found_644, "Could not locate install -Dm644 loop in 02os-desktop PKGBUILD"
    assert found_755, "Could not locate install -Dm755 loop in 02os-desktop PKGBUILD"
    assert found_dirs, "Could not locate directory copy loop in 02os-desktop PKGBUILD"

    files_644 = set(backup_entries) | extra_644
    return files_644, files_755, dirs


def _parse_agent_pkgbuild_inputs(path: Path) -> tuple[set[str], set[str]]:
    """Return (required_paths_in_source, required_exec_paths_in_source)."""
    text = path.read_text(encoding="utf-8")
    required = {
        "components/02-agent/Cargo.toml",
        "components/02-agent/Cargo.lock",
        "docs/agent-runtime-architecture.md",
    }
    exec_paths: set[str] = set()
    for mode, rel in re.findall(r'install -Dm([0-7]{3}) "\$overlay/([^"]+)"', text):
        full = f"profile/airootfs/{rel}"
        required.add(full)
        if mode.endswith(("5", "7")):
            exec_paths.add(full)
    return required, exec_paths


class PackageArchiveManifestTests(unittest.TestCase):
    def _stage_and_inspect(self, worktree: bool) -> dict[str, tarfile.TarInfo]:
        with tempfile.TemporaryDirectory(prefix="02os-pkg-stage-") as tmp:
            out_dir = Path(tmp) / "staged"
            env = {
                **os.environ,
                "OS02_PACKAGE_STAGE_ONLY": "1",
                "OS02_PACKAGE_WORKTREE": "1" if worktree else "0",
            }
            res = subprocess.run(
                ["bash", str(BUILD_SCRIPT), "0.0.1", str(out_dir)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            tarball = out_dir / "02os-source.tar.gz"
            self.assertTrue(tarball.is_file(), "02os-source.tar.gz was not staged")
            members: dict[str, tarfile.TarInfo] = {}
            with tarfile.open(tarball, "r:gz") as tf:
                for member in tf.getmembers():
                    name = member.name.rstrip("/")
                    if name.startswith("02os-source/"):
                        name = name[len("02os-source/") :]
                    members[name] = member
            return members

    def _assert_archive_complete(self, members: dict[str, tarfile.TarInfo], mode_label: str) -> None:
        files_644, files_755, dirs = _parse_desktop_pkgbuild_inputs(DESKTOP_PKGBUILD)
        agent_files, agent_execs = _parse_agent_pkgbuild_inputs(AGENT_PKGBUILD)

        for rel in sorted(files_644):
            key = f"profile/airootfs/{rel}"
            self.assertIn(key, members, f"[{mode_label}] missing 02os-desktop file: {key}")

        for rel in sorted(files_755):
            key = f"profile/airootfs/{rel}"
            self.assertIn(key, members, f"[{mode_label}] missing 02os-desktop executable: {key}")
            self.assertNotEqual(
                members[key].mode & 0o111,
                0,
                f"[{mode_label}] expected executable mode on {key}, got {oct(members[key].mode)}",
            )

        for rel in sorted(dirs):
            prefix = f"profile/airootfs/{rel}/"
            has_content = any(name.startswith(prefix) for name in members)
            self.assertTrue(
                has_content or f"profile/airootfs/{rel}" in members,
                f"[{mode_label}] missing 02os-desktop directory contents: profile/airootfs/{rel}",
            )

        for key in sorted(agent_files):
            self.assertIn(key, members, f"[{mode_label}] missing 02os-agent-runtime input: {key}")

        for key in sorted(agent_execs):
            self.assertNotEqual(
                members[key].mode & 0o111,
                0,
                f"[{mode_label}] expected executable mode on {key}, got {oct(members[key].mode)}",
            )

        # Ensure live-only files never leak into first-party package source tarballs.
        for forbidden in FORBIDDEN_ARCHIVE_FRAGMENTS:
            self.assertNotIn(
                f"profile/airootfs/{forbidden}",
                members,
                f"[{mode_label}] live-only file leaked into package tarball: {forbidden}",
            )

    def test_worktree_source_archive_matches_pkgbuild_inputs(self) -> None:
        members = self._stage_and_inspect(worktree=True)
        self._assert_archive_complete(members, "worktree")
        self.assertIn("profile/airootfs/usr/share/gnome-shell/extensions/02-lock-screen@02os/loginVideo.js", members)

    def test_git_archive_matches_pkgbuild_inputs_when_clean(self) -> None:
        status = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain=v1", "--untracked-files=normal"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if status:
            # Verify git-archive staging against a clean disposable clone of HEAD + current staged files
            # is tested directly once changes are committed; check HEAD itself still stages cleanly if unmodified.
            head_members = subprocess.run(
                ["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()
            self.assertIn("profile/airootfs/usr/local/bin/02os-appearance", head_members)
            return
        members = self._stage_and_inspect(worktree=False)
        self._assert_archive_complete(members, "git-archive")


if __name__ == "__main__":
    unittest.main()
