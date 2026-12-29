import unittest
from unittest.mock import Mock, patch

from scripts import multi_ai_review


class MultiAIReviewTests(unittest.TestCase):
    def test_prompt_caps_diff_and_marks_it_untrusted(self):
        diff = "x" * (multi_ai_review.MAX_DIFF_CHARS + 100)
        prompt = multi_ai_review._review_prompt("owner/repo", 12, diff)
        self.assertIn("untrusted", prompt.lower())
        self.assertEqual(len(prompt.split("\n\n", 1)[1]), multi_ai_review.MAX_DIFF_CHARS)

    def test_report_marks_missing_provider_and_keeps_read_only_policy(self):
        report = multi_ai_review.render_report(
            "owner/repo", 12, {"Claude": "No material issues."}
        )
        self.assertIn("No material issues.", report)
        self.assertIn("Not configured or unavailable", report)
        self.assertIn("read-only review", report)
        self.assertIn("Do not merge based solely", report)

    def test_workflow_uses_trusted_pull_request_target_and_manual_dispatch(self):
        workflow = (multi_ai_review.Path(__file__).parents[1] / ".github" / "workflows" / "multi_ai_review.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request_target:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("pr_number:", workflow)
        self.assertIn("pull-requests: read", workflow)
        self.assertIn("contents: read", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertNotIn("pull_request:", workflow)
        self.assertNotIn("github.event.pull_request.draft == false", workflow)

    @patch("scripts.multi_ai_review.requests.post")
    def test_claude_response_is_extracted_without_echoing_key(self, post):
        response = Mock()
        response.json.return_value = {
            "content": [{"type": "text", "text": "Potential race condition."}]
        }
        post.return_value = response
        result = multi_ai_review.call_claude("secret-test-key", "test-model", "review this")
        self.assertEqual(result, "Potential race condition.")
        args, kwargs = post.call_args
        self.assertEqual(args[0], multi_ai_review.ANTHROPIC_URL)
        self.assertEqual(kwargs["headers"]["x-api-key"], "secret-test-key")
        self.assertNotIn("secret-test-key", str(kwargs["json"]))

    @patch("scripts.multi_ai_review.requests.post")
    def test_gemini_response_is_extracted(self, post):
        response = Mock()
        response.json.return_value = {
            "status": "completed",
            "steps": [{
                "type": "model_output",
                "content": [{"type": "text", "text": "Check boundary validation."}]
            }]
        }
        post.return_value = response
        result = multi_ai_review.call_gemini("secret-test-key", "test-model", "review this")
        self.assertEqual(result, "Check boundary validation.")
        args, kwargs = post.call_args
        self.assertEqual(args[0], multi_ai_review.GEMINI_URL)
        self.assertEqual(kwargs["json"]["model"], "test-model")
        self.assertEqual(kwargs["json"]["input"], "review this")
        self.assertIs(kwargs["json"]["store"], False)
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "secret-test-key")
        self.assertNotIn("secret-test-key", str(kwargs["json"]))


if __name__ == "__main__":
    unittest.main()
