import io
import json
import os
import zipfile
import sys
import unittest
from unittest.mock import patch
from urllib.request import Request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
import sentinel_report


class SentinelArtifactStateSecurityTests(unittest.TestCase):
    def test_cross_host_artifact_redirect_strips_github_bearer_token(self):
        request = Request(
            "https://api.github.com/repos/example/repo/actions/artifacts/1/zip",
            headers={"Authorization": "Bearer TOP_SECRET"},
        )
        redirected = sentinel_report._StripAuthorizationOnCrossHostRedirect().redirect_request(
            request, None, 302, "Found", {},
            "https://artifact-storage.example/blob.zip",
        )
        self.assertIsNotNone(redirected)
        self.assertIsNone(redirected.get_header("Authorization"))
        self.assertNotIn("Authorization", redirected.unredirected_hdrs)

    def test_same_host_redirect_preserves_required_api_authorization(self):
        request = Request(
            "https://api.github.com/repos/example/repo/actions/artifacts/1",
            headers={"Authorization": "Bearer TOP_SECRET"},
        )
        redirected = sentinel_report._StripAuthorizationOnCrossHostRedirect().redirect_request(
            request, None, 302, "Found", {},
            "https://api.github.com/repos/example/repo/actions/artifacts/1/zip",
        )
        self.assertEqual(redirected.get_header("Authorization"), "Bearer TOP_SECRET")

    @patch("sentinel_report._open_artifact_download")
    @patch("sentinel_report.github_get")
    def test_orderbook_artifact_uses_secure_bounded_download(self, github_get, open_download):
        report = {"overall_status": "INTEGRITY_OK_FRESH_REGULAR"}
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w") as archive:
            archive.writestr("reports/orderbook_archive_quality_report.json", json.dumps(report))
        github_get.return_value = {
            "artifacts": [{
                "name": "toobit-orderbook-quality-report",
                "expired": False,
                "archive_download_url": "https://api.github.com/artifact/1/zip",
            }]
        }
        open_download.return_value = io.BytesIO(archive_buffer.getvalue())

        result = sentinel_report.fetch_orderbook_quality_report(
            "example/repo", 123, "test-token"
        )

        self.assertEqual(result, report)
        request = open_download.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(open_download.call_args.kwargs, {"timeout": 30})

    @patch("sentinel_report._open_artifact_download")
    @patch("sentinel_report.github_get")
    def test_orderbook_artifact_rejects_oversized_download(self, github_get, open_download):
        github_get.return_value = {
            "artifacts": [{
                "name": "toobit-orderbook-quality-report",
                "expired": False,
                "archive_download_url": "https://api.github.com/artifact/1/zip",
            }]
        }
        open_download.return_value = io.BytesIO(b"x" * (5 * 1024 * 1024 + 1))

        result = sentinel_report.fetch_orderbook_quality_report(
            "example/repo", 123, "test-token"
        )

        self.assertIsNone(result)
        self.assertEqual(open_download.call_count, 1)

    @patch("sentinel_report.github_get", return_value={"artifacts": []})
    def test_dedupe_state_ignores_pull_request_and_non_main_runs(self, github_get):
        runs = [
            {
                "id": 10, "name": "FANDOGH SENTINEL X", "status": "completed",
                "event": "pull_request", "head_branch": "feature/branch",
                "created_at": "2026-12-30T20:00:00Z",
            },
            {
                "id": 11, "name": "FANDOGH SENTINEL X", "status": "completed",
                "event": "push", "head_branch": "feature/branch",
                "created_at": "2026-12-30T19:59:00Z",
            },
            {
                "id": 12, "name": "FANDOGH SENTINEL X", "status": "completed",
                "event": "push", "head_branch": "main",
                "created_at": "2026-12-30T19:58:00Z",
            },
        ]
        fingerprints, source_run_id = sentinel_report.fetch_previous_notification_state(
            runs, "example/repo", "test-token", current_run_id=99,
        )
        self.assertEqual(fingerprints, [])
        self.assertIsNone(source_run_id)
        github_get.assert_called_once_with(
            "/repos/example/repo/actions/runs/12/artifacts?per_page=100",
            "test-token",
        )


if __name__ == "__main__":
    unittest.main()
