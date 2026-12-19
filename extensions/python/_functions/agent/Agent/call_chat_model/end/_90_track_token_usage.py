from helpers.extension import Extension
from usr.plugins.token_tracking.helpers.capture import capture_legacy, capture_safely


class TrackTokenUsage(Extension):
    def execute(self, data: dict | None = None, **kwargs):
        capture_safely(capture_legacy, self.agent, data)
