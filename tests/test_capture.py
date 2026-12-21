import unittest
from types import SimpleNamespace
from unittest.mock import patch

from helpers.llm_result import LLMResult
from usr.plugins.token_tracking.helpers import capture


class Model:
    provider = "openai"
    model_name = "openai/test"


def make_agent():
    class Context(SimpleNamespace):
        def get_data(self, key, recursive=True):
            return self.data.get(key)

    context = Context(id="ctx", name="Chat", data={}, type=SimpleNamespace(value="user"))
    return SimpleNamespace(
        context=context,
        number=2,
        config=SimpleNamespace(profile="agent0"),
        get_chat_model=lambda: Model(),
        get_utility_model=lambda: Model(),
    )


class CaptureTests(unittest.TestCase):
    def test_modern_exact_usage_and_stable_event_id(self):
        events = []
        data = {"kwargs": {"messages": ["ignored"]}, "result": LLMResult.from_chat(response="hello", usage={"prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 3}}), "exception": None}
        with patch.object(capture.store, "record_event", side_effect=lambda event: events.append(event) or True), patch.object(capture.notify, "changed"):
            self.assertTrue(capture.capture_modern(make_agent(), data))
            self.assertTrue(capture.capture_modern(make_agent(), data))
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["event_id"], events[1]["event_id"])
        self.assertEqual(events[0]["accuracy"], "exact")
        self.assertEqual(events[0]["input_tokens"], 10)
        self.assertEqual(events[0]["cached_tokens"], 3)
        self.assertEqual(events[0]["agent_number"], 2)

    def test_modern_usage_with_wrapper_details_extracts_cache(self):
        events = []

        class PromptTokensDetailsWrapper:
            def model_dump(self):
                return {"cached_tokens": 4608, "audio_tokens": None}

        result = LLMResult.from_chat(response="hello", usage={"input_tokens": 5520, "output_tokens": 10, "prompt_tokens_details": PromptTokensDetailsWrapper()})
        with patch.object(capture.store, "record_event", side_effect=lambda event: events.append(event) or True), patch.object(capture.notify, "changed"):
            self.assertTrue(capture.capture_modern(make_agent(), {"kwargs": {"messages": ["ignored"]}, "result": result, "exception": None}))
        self.assertEqual(events[0]["cached_tokens"], 4608)
        self.assertEqual(events[0]["accuracy"], "exact")

    def test_partial_usage_is_estimated_and_content_is_not_persisted(self):
        events = []
        result = LLMResult.from_chat(response="hello", usage={"input_tokens": 12})
        with patch.object(capture.store, "record_event", side_effect=lambda event: events.append(event) or True), patch.object(capture.notify, "changed"):
            capture.capture_modern(make_agent(), {"kwargs": {"messages": ["private prompt"]}, "result": result, "exception": None})
        self.assertEqual(events[0]["accuracy"], "estimated")
        self.assertEqual(events[0]["input_tokens"], 12)
        self.assertFalse(events[0]["input_estimated"])
        self.assertTrue(events[0]["output_estimated"])
        self.assertNotIn("private prompt", str(events[0]))

    def test_failed_calls_without_complete_provider_usage_are_not_recorded(self):
        with patch.object(capture.store, "record_event") as record:
            self.assertFalse(capture.capture_modern(make_agent(), {"kwargs": {}, "result": None, "exception": RuntimeError("failed")}))
            self.assertFalse(capture.capture_modern(make_agent(), {"kwargs": {}, "result": LLMResult.from_chat(response="partial", usage={}), "exception": RuntimeError("failed")}))
            self.assertFalse(capture.capture_legacy(make_agent(), {"kwargs": {}, "result": None, "exception": RuntimeError("failed")}))
            self.assertFalse(capture.capture_utility(make_agent(), {"kwargs": {}, "result": None, "exception": RuntimeError("failed")}))
            record.assert_not_called()

    def test_failed_modern_call_with_complete_provider_usage_is_recorded(self):
        events = []
        result = LLMResult.from_chat(response="partial", usage={"input_tokens": 10, "output_tokens": 2})
        with patch.object(capture.store, "record_event", side_effect=lambda event: events.append(event) or True), patch.object(capture.notify, "changed"):
            self.assertTrue(capture.capture_modern(make_agent(), {"kwargs": {}, "result": result, "exception": RuntimeError("failed after usage")}))
        self.assertEqual(events[0]["accuracy"], "exact")
        self.assertEqual(events[0]["input_tokens"], 10)
        self.assertEqual(events[0]["output_tokens"], 2)

    def test_capture_failure_does_not_break_agent(self):
        with patch.object(capture, "capture_modern", side_effect=RuntimeError("database unavailable")):
            capture.capture_safely(capture.capture_modern, make_agent(), {})


if __name__ == "__main__":
    unittest.main()
