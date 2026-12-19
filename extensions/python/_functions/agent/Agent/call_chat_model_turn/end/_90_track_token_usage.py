"""Record normalized usage after the modern chat-model turn."""

from helpers.extension import Extension
from usr.plugins.token_tracking.helpers.capture import capture_modern, capture_safely


class TrackTokenUsage(Extension):
    def execute(self, data: dict | None = None, **kwargs):
        capture_safely(capture_modern, self.agent, data)
