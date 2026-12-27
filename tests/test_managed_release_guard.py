"""Managed update-data mode without public writers."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from check_pages_candidate import check  # noqa: E402
from managed_release_guard import is_managed_release, verify_validation_only  # noqa: E402


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


class ManagedReleaseGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Vault Test")
        git(self.repo, "config", "user.email", "vault-test@example.invalid")
        (self.repo / "payload.txt").write_text("first\n", encoding="utf-8")
        git(self.repo, "add", "payload.txt")

    def tearDown(self):
        self.temp.cleanup()

    def commit(self, subject: str, trailer: str | None = None) -> str:
        args = ["commit", "-q", "-m", subject]
        if trailer is not None:
            args.extend(("-m", trailer))
        git(self.repo, *args)
        return git(self.repo, "rev-parse", "HEAD")

    def test_exact_managed_trailer_and_clean_validation(self):
        head = self.commit("Update ranking scores and awards",
                           "Vault-Managed-Release: true\nVault-Manifest-SHA256: abc123")
        self.assertTrue(is_managed_release(self.repo))
        verify_validation_only(head, self.repo)
        (self.repo / "payload.txt").write_text("dirty\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "dirty"):
            verify_validation_only(head, self.repo)

    def test_legacy_and_malformed_trailers_do_not_activate_managed_mode(self):
        self.commit("Legacy Excel update")
        self.assertFalse(is_managed_release(self.repo))
        for message in ("Vault-Managed-Release: TRUE",
                        "Vault-Managed-Release: false",
                        "Vault-Managed-Release true",
                        "Vault-Managed-Release: true\nVault-Managed-Release: false"):
            (self.repo / "payload.txt").write_text(message + "\n", encoding="utf-8")
            git(self.repo, "add", "payload.txt")
            self.commit("Malformed trailer", message)
            self.assertFalse(is_managed_release(self.repo), message)

    def test_child_commit_is_rejected(self):
        head = self.commit("Managed", "Vault-Managed-Release: true")
        (self.repo / "payload.txt").write_text("second\n", encoding="utf-8")
        git(self.repo, "add", "payload.txt")
        self.commit("Unexpected child")
        with self.assertRaisesRegex(ValueError, "HEAD differs"):
            verify_validation_only(head, self.repo)

    def test_pages_accepts_only_current_managed_sha(self):
        # Stand-in for origin using only this disposable local repository.
        git(self.repo, "remote", "add", "origin", ".")
        sha = self.commit("Candidate", "Vault-Managed-Release: true")
        git(self.repo, "branch", "-M", "main")
        env = dict(GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="push",
                   GITHUB_RUN_ATTEMPT="1", GITHUB_SHA=sha, TESTED_SHA=sha)
        check(env, self.repo)
        check(dict(env, GITHUB_EVENT_NAME="workflow_dispatch"), self.repo)
        for change in [dict(GITHUB_REF="refs/heads/topic"), dict(GITHUB_EVENT_NAME="pull_request"),
                       dict(GITHUB_RUN_ATTEMPT="2"), dict(TESTED_SHA=""),
                       dict(TESTED_SHA="0" * 40), dict(GITHUB_SHA="0" * 40)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(dict(env, **change), self.repo)
        (self.repo / "payload.txt").write_text("second", encoding="utf-8")
        git(self.repo, "add", "payload.txt")
        other = self.commit("Unvalidated")
        with self.assertRaisesRegex(ValueError, "checkout"):
            check(env, self.repo)
        with self.assertRaisesRegex(ValueError, "trailer"):
            check(dict(env, TESTED_SHA=other, GITHUB_SHA=other), self.repo)
        git(self.repo, "checkout", "--detach", sha)
        with self.assertRaisesRegex(ValueError, "advanced"):
            check(env, self.repo)

    def test_pages_dependencies_and_artifact(self):
        workflows = REPO / ".github" / "workflows"
        quality = (workflows / "quality.yml").read_text(encoding="utf-8")
        pages = (workflows / "deploy-pages.yml").read_text(encoding="utf-8")
        self.assertIn("browser: [chromium, webkit]", quality)
        self.assertIn("needs: [quality, browser, firebase-rules]", quality)
        self.assertIn("jobs.validated.outputs.sha", quality)
        self.assertIn("uses: ./.github/workflows/quality.yml", pages)
        self.assertIn("needs: checks", pages)
        self.assertIn("needs.checks.outputs.tested_sha == github.sha", pages)
        self.assertIn("ref: ${{ needs.checks.outputs.tested_sha }}", pages)
        self.assertIn("verify --expected-sha", pages)
        self.assertIn("name: ${{ env.PAGES_PACKAGE }}", pages)
        self.assertIn("artifact_name: ${{ env.PAGES_PACKAGE }}", pages)
        upload = pages.index("actions/upload-pages-artifact@")
        final_check = pages.rindex("python scripts/check_pages_candidate.py")
        self.assertLess(upload, final_check)
        self.assertLess(final_check, pages.index("actions/deploy-pages@"))
        self.assertIn("if: success() && !cancelled()", pages[final_check:])

    def test_workflow_is_read_only_and_preserves_monitor_job_name(self):
        workflow = (REPO / ".github" / "workflows" / "update-data.yml").read_text(encoding="utf-8")
        managed = workflow.split("  validate_managed:\n", 1)[1].split("  reject_unmanaged:\n", 1)[0]
        inert = workflow.split("  convert-and-deploy:\n", 1)[1]
        self.assertIn("if: needs.detect_release.outputs.managed == 'true'", managed)
        self.assertIn("contents: read", managed)
        self.assertIn("persist-credentials: false", managed)
        for writer in ("python convert.py", "python scripts/optimize_generated_covers.py",
                       "python scripts/build_review_photos.py", "python scripts/build_seo_pages.py",
                       "git add", "git commit", "git push"):
            self.assertNotIn(writer, workflow)
        self.assertIn("if: ${{ false }}", inert)
        self.assertNotIn("contents: write", workflow)
        pages = (REPO / ".github" / "workflows" / "deploy-pages.yml").read_text(encoding="utf-8")
        self.assertIn("Require Managed Release", pages)


if __name__ == "__main__":
    unittest.main()
