"""Pure checks for the update transaction. These do not run Pacman."""
import datetime as dt
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


UPDATER_DIR = Path(__file__).resolve().parents[1]
ROOT = UPDATER_DIR.parents[1]
sys.path.insert(0, str(UPDATER_DIR))
import transaction as tx
from transaction import Transaction, UpdateError, pacman_error, parse_plan, validate_publication


class TransactionTests(unittest.TestCase):
    def test_pacman_errors_map_to_stable_codes(self):
        self.assertEqual(pacman_error("database is locked"), "package-manager-busy")
        self.assertEqual(pacman_error("invalid or corrupted package (PGP signature)"), "verification-failed")
        self.assertEqual(pacman_error("no space left on device"), "insufficient-storage")
        self.assertEqual(pacman_error("failed to retrieve some files"), "repository-unavailable")
        self.assertEqual(pacman_error("conflicting files"), "dependency-conflict")

    def test_publication_rejects_replay_and_accepts_the_next_sequence(self):
        now = dt.datetime(2026, 11, 30, tzinfo=dt.UTC)
        publication = {
            "sequence": 2,
            "issued_at": "2026-11-30T00:00:00Z",
            "expires_at": "2026-12-20T00:00:00Z",
        }
        digest = "a" * 64
        self.assertEqual(
            validate_publication(publication, {"sequence": 1, "digest": "b" * 64}, digest, now),
            {"sequence": 2, "digest": digest},
        )
        with self.assertRaises(UpdateError) as replayed:
            validate_publication(publication, {"sequence": 2, "digest": "b" * 64}, digest, now)
        self.assertEqual(replayed.exception.code, "release-replayed")

    def test_plan_parser_keeps_one_row_per_package(self):
        plan = parse_plan(
            "02os|02os-desktop|2026.11.30-1|100|02os-desktop-2026.11.30-1-any.pkg.tar.zst",
            {"02os-desktop": "2026.11.29-1"},
        )
        self.assertEqual(plan[0]["installed"], "2026.11.29-1")
        self.assertEqual(plan[0]["target"], "2026.11.30-1")
        with self.assertRaises(UpdateError) as manual:
            parse_plan("replace linux with linux-lts?", {})
        self.assertEqual(manual.exception.code, "manual-transaction-required")

    def test_missing_trust_raises_trust_not_configured(self):
        with tempfile.TemporaryDirectory(prefix="02os-trust-missing-") as tmp:
            missing = Path(tmp) / "trust.json"
            with patch.object(tx, "TRUST", missing):
                with self.assertRaises(UpdateError) as exc:
                    Transaction(lambda *_args: None).check({})
            self.assertEqual(exc.exception.code, "trust-not-configured")

    def test_build_package_repo_publication_passes_updater_validation(self):
        spec = importlib.util.spec_from_file_location(
            "build_package_repo", ROOT / "scripts/build-package-repo.py"
        )
        repo_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(repo_mod)
        pub = repo_mod.next_publication(None, validity_days=21)
        now = dt.datetime.now(dt.UTC)
        digest = "c" * 64
        record = validate_publication(pub, {}, digest, now)
        self.assertEqual(record, {"sequence": 1, "digest": digest})

    def test_check_service_guards_unconfigured_trust(self):
        service = (UPDATER_DIR / "02os-updater-check.service").read_text(encoding="utf-8")
        self.assertIn("ConditionPathExists=/etc/02os-updater/trust.json", service)


if __name__ == "__main__":
    unittest.main()
