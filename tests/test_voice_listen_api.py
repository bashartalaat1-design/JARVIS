"""The four listener routes and the SSE stream, driven by a fake listener.

Nothing here touches a microphone, a model or the network: the fake listener
answers like the real one and the real router is built around it, so the paths,
the status codes and the event format are the ones that ship.
"""
import asyncio
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from jarvis.api.voice_listen_api import build_listen_router, event_stream
from jarvis.voice.listen_state import ListenState, ListenStore

EXPECTED_ROUTES = {
    "/api/voice/listen/start",
    "/api/voice/listen/stop",
    "/api/voice/listen/status",
    "/api/voice/listen/events",
}


class FakeListener:
    """A listener that reports whatever the test set, and records the calls."""

    def __init__(self, *, state: str = "off", missing=None, error: str = "", device: str = "Microphone (Realtek)"):
        self.store = ListenStore()
        self.calls: list[str] = []
        self._state = state
        self._missing = list(missing or [])
        self._error = error
        self._device = device
        self._transcript = ""

    def status(self):
        return {
            "state": self._state,
            "device": self._device,
            "last_transcript": self._transcript,
            "last_error": self._error,
            "missing": list(self._missing),
            "enabled": False,
            "local_only": True,
            "audio_persisted": False,
        }

    def start(self):
        self.calls.append("start")
        if self._missing:
            self._state = "error"
            self._error = "The wake-word listener cannot start. Missing: " + "; ".join(self._missing)
        else:
            self._state = "starting"
        return self.status()

    def stop(self):
        self.calls.append("stop")
        self._state = "off"
        return self.status()


def endpoints(listener):
    router = build_listen_router(listener)
    return {route.path: route.endpoint for route in router.routes}


class RouteShapeTests(unittest.TestCase):
    def test_the_four_routes_are_registered(self):
        router = build_listen_router(FakeListener())
        self.assertEqual({route.path for route in router.routes}, EXPECTED_ROUTES)

    def test_methods_match_the_contract(self):
        router = build_listen_router(FakeListener())
        methods = {route.path: sorted(route.methods) for route in router.routes}
        self.assertEqual(methods["/api/voice/listen/start"], ["POST"])
        self.assertEqual(methods["/api/voice/listen/stop"], ["POST"])
        self.assertEqual(methods["/api/voice/listen/status"], ["GET"])
        self.assertEqual(methods["/api/voice/listen/events"], ["GET"])


class StatusRouteTests(unittest.TestCase):
    def test_status_answers_when_the_listener_is_off(self):
        result = endpoints(FakeListener())["/api/voice/listen/status"]()
        self.assertEqual(result["state"], "off")
        self.assertTrue(result["local_only"])
        self.assertFalse(result["audio_persisted"])

    def test_status_answers_when_everything_is_missing(self):
        missing = ["sounddevice (microphone capture)", "faster_whisper (local speech-to-text)"]
        result = endpoints(FakeListener(missing=missing))["/api/voice/listen/status"]()
        self.assertEqual(result["missing"], missing)

    def test_status_names_the_device_and_the_last_transcript(self):
        listener = FakeListener()
        listener._transcript = "إيه الأخبار"
        result = endpoints(listener)["/api/voice/listen/status"]()
        self.assertEqual(result["device"], "Microphone (Realtek)")
        self.assertEqual(result["last_transcript"], "إيه الأخبار")


class StartStopTests(unittest.TestCase):
    def test_start_returns_the_starting_state_at_once(self):
        listener = FakeListener()
        result = endpoints(listener)["/api/voice/listen/start"]()
        self.assertEqual(result["state"], "starting")
        self.assertEqual(listener.calls, ["start"])

    def test_start_reports_missing_packages_as_503_with_their_names(self):
        listener = FakeListener(missing=["openwakeword (wake word) or vosk plus JARVIS_VOSK_MODEL (offline fallback)"])
        with self.assertRaises(HTTPException) as caught:
            endpoints(listener)["/api/voice/listen/start"]()
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.detail["state"], "error")
        self.assertIn("openwakeword", " ".join(caught.exception.detail["missing"]))
        self.assertIn("openwakeword", caught.exception.detail["last_error"])

    def test_stop_is_idempotent(self):
        listener = FakeListener()
        stop = endpoints(listener)["/api/voice/listen/stop"]
        self.assertEqual(stop()["state"], "off")
        self.assertEqual(stop()["state"], "off")
        self.assertEqual(listener.calls, ["stop", "stop"])


class EventStreamTests(unittest.TestCase):
    def test_first_frame_is_a_state_snapshot(self):
        listener = FakeListener(state="idle")

        async def run():
            agen = event_stream(listener, None)
            first = await agen.__anext__()
            await agen.aclose()
            return first

        first = asyncio.run(run())
        self.assertIn("event: state", first)
        self.assertIn('"state":"idle"', first)
        self.assertTrue(first.endswith("\n\n"))

    def test_a_published_event_reaches_the_stream(self):
        listener = FakeListener(state="idle")

        async def run():
            agen = event_stream(listener, None)
            first = await agen.__anext__()
            listener.store.partial("افتح")
            second = await agen.__anext__()
            await agen.aclose()
            return first, second

        first, second = asyncio.run(run())
        self.assertIn("event: state", first)
        self.assertIn("event: partial", second)
        self.assertIn("افتح", second)

    def test_the_subscriber_is_removed_when_the_client_goes(self):
        listener = FakeListener(state="idle")

        async def run():
            agen = event_stream(listener, None)
            await agen.__anext__()
            self.assertEqual(listener.store.subscriber_count, 1)
            await agen.aclose()

        asyncio.run(run())
        self.assertEqual(listener.store.subscriber_count, 0)

    def test_a_quiet_stream_sends_a_heartbeat(self):
        listener = FakeListener(state="idle")

        async def run():
            agen = event_stream(listener, None)
            await agen.__anext__()
            heartbeat = await agen.__anext__()
            await agen.aclose()
            return heartbeat

        with patch("jarvis.api.voice_listen_api.HEARTBEAT_SECONDS", 0.01), patch(
            "jarvis.api.voice_listen_api.POLL_SECONDS", 0.005
        ):
            heartbeat = asyncio.run(run())
        self.assertEqual(heartbeat, ": heartbeat\n\n")

    def test_a_disconnected_client_ends_the_stream(self):
        listener = FakeListener(state="idle")

        class Disconnected:
            async def is_disconnected(self):
                return True

        async def run():
            agen = event_stream(listener, Disconnected())
            await agen.__anext__()  # the snapshot always goes out first
            with self.assertRaises(StopAsyncIteration):
                await agen.__anext__()

        asyncio.run(run())
        self.assertEqual(listener.store.subscriber_count, 0)


class StreamingResponseTests(unittest.TestCase):
    def test_the_events_route_returns_a_text_event_stream(self):
        listener = FakeListener(state="idle")
        router = build_listen_router(listener)
        route = next(route for route in router.routes if route.path.endswith("/events"))

        class Request:
            async def is_disconnected(self):
                return False

        async def run():
            response = await route.endpoint(Request())
            return response

        response = asyncio.run(run())
        self.assertEqual(response.media_type, "text/event-stream")
        self.assertEqual(response.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
