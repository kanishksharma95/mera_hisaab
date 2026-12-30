"""Project test runner.

Its one job today is to make live model calls impossible during tests.

A streaming view returns a lazy generator, so a test that reads the response
*after* its ``mock.patch`` block has exited will quietly run the real agent —
spending real Gemini quota and making the test's result depend on whatever the
model happened to say. That is easy to write by accident and invisible when it
happens: the test still passes, just for the wrong reason.

Flipping ``ASSISTANT_ALLOW_LIVE_CALLS`` off here means any such slip fails
loudly and deterministically instead.
"""
from django.conf import settings
from django.test.runner import DiscoverRunner


class NoLiveAgentTestRunner(DiscoverRunner):
    """DiscoverRunner that refuses to let the test suite call the real agent."""

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        settings.ASSISTANT_ALLOW_LIVE_CALLS = False
