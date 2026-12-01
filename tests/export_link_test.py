"""
Unit tests for get_export_link's wait on a slow export. No API token needed.
"""

import io
import json
import os
import pickle
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from felt_python import ExportFailedError, ExportTimeoutError, get_export_link

POLL_ENDPOINT = "https://felt.com/api/v2/maps/m/layers/l/custom_exports/e"
PROCESSING = {"status": "processing", "poll_endpoint": POLL_ENDPOINT}
IN_PROGRESS = {"status": "in_progress", "download_url": None}
COMPLETED = {"status": "completed", "download_url": "https://files/layer.gpkg"}


class Response(io.BytesIO):
    def __init__(self, body, headers=None, status=200):
        super().__init__(json.dumps(body).encode())
        self.headers = headers or {}
        self.status = status


def processing(headers=None):
    return Response(PROCESSING, headers, status=202)


class FeltExportLinkTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.oversleep = 0.0
        self.requests = []
        for name, fake in (("monotonic", self.monotonic), ("sleep", self.sleep)):
            patcher = mock.patch(f"felt_python.layers.time.{name}", fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds + self.oversleep

    def respond(self, *responses):
        queue = list(responses)

        def make_request(**kwargs):
            self.requests.append((self.now, kwargs.get("timeout")))
            result = queue.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result if isinstance(result, Response) else Response(result)

        return mock.patch("felt_python.layers.make_request", side_effect=make_request)

    def request_times(self):
        return [at for at, _ in self.requests]

    def test_returns_the_link_when_the_export_is_ready(self):
        with self.respond({"export_link": "https://files/layer.gpkg"}):
            self.assertEqual(get_export_link("m", "l"), "https://files/layer.gpkg")
        self.assertEqual(self.request_times(), [0])

    def test_waits_retry_after_before_every_poll(self):
        with self.respond(
            processing({"Retry-After": "3"}),
            {"status": "pending", "download_url": None},
            IN_PROGRESS,
            COMPLETED,
        ) as request:
            self.assertEqual(get_export_link("m", "l"), "https://files/layer.gpkg")
        self.assertEqual(request.call_args.kwargs["url"], POLL_ENDPOINT)
        self.assertEqual(self.request_times(), [0, 3, 6, 9])

    def test_polls_every_five_seconds_without_a_usable_retry_after(self):
        for value in (
            None,
            "",
            "-1",
            "nan",
            "inf",
            "1.5",
            "Wed, 21 Oct 2026 07:28:00 GMT",
            "\uff13",
        ):
            with self.subTest(value=value):
                self.now, self.requests = 0.0, []
                headers = {} if value is None else {"Retry-After": value}
                with self.respond(processing(headers), COMPLETED):
                    get_export_link("m", "l")
                self.assertEqual(self.request_times(), [0, 5])

    def test_strips_whitespace_around_retry_after(self):
        with self.respond(processing({"Retry-After": " 3 "}), COMPLETED):
            get_export_link("m", "l")
        self.assertEqual(self.request_times(), [0, 3])

    def test_a_huge_retry_after_leaves_no_time_to_poll(self):
        for digits in (10, 310, 4301):
            with self.subTest(digits=digits):
                self.now, self.requests = 0.0, []
                headers = {"Retry-After": "9" * digits}
                with self.respond(processing(headers)):
                    with self.assertRaises(ExportTimeoutError):
                        get_export_link("m", "l")
                self.assertEqual(self.request_times(), [0])

    def test_ignores_leading_zeros_in_retry_after(self):
        for value, first_poll in (("0000000003", 3), ("0000000000", 1)):
            with self.subTest(value=value):
                self.now, self.requests = 0.0, []
                headers = {"Retry-After": value}
                with self.respond(processing(headers), COMPLETED):
                    get_export_link("m", "l")
                self.assertEqual(self.request_times(), [0, first_poll])

    def test_a_nine_digit_retry_after_is_still_a_delay(self):
        headers = {"Retry-After": "999999999"}
        with self.respond(processing(headers), COMPLETED):
            get_export_link("m", "l", timeout=2 * 10**9)
        self.assertEqual(self.request_times(), [0, 999999999])

    def test_waits_at_least_a_second_between_polls(self):
        with self.respond(processing({"Retry-After": "0"}), COMPLETED):
            get_export_link("m", "l")
        self.assertEqual(self.request_times(), [0, 1])

    def test_raises_when_the_export_fails(self):
        with self.respond(processing(), {"status": "failed", "download_url": None}):
            with self.assertRaises(ExportFailedError) as raised:
                get_export_link("m", "l")
        self.assertEqual(raised.exception.poll_endpoint, POLL_ENDPOINT)

    def test_gives_up_before_a_poll_would_pass_the_timeout(self):
        with self.respond(processing(), IN_PROGRESS, IN_PROGRESS, IN_PROGRESS):
            with self.assertRaises(ExportTimeoutError) as raised:
                get_export_link("m", "l", timeout=12)
        self.assertEqual(raised.exception.poll_endpoint, POLL_ENDPOINT)
        self.assertEqual(self.requests, [(0, None), (5, 7), (10, 2)])
        self.assertEqual(self.now, 10)

    def test_a_timeout_equal_to_the_interval_does_not_poll(self):
        with self.respond(processing()):
            with self.assertRaises(ExportTimeoutError):
                get_export_link("m", "l", timeout=5)
        self.assertEqual(self.request_times(), [0])
        self.assertEqual(self.now, 0)

    def test_does_not_poll_after_oversleeping_the_timeout(self):
        self.oversleep = 2
        with self.respond(processing()):
            with self.assertRaises(ExportTimeoutError):
                get_export_link("m", "l", timeout=6)
        self.assertEqual(self.request_times(), [0])
        self.assertEqual(self.now, 7)

    def test_does_not_poll_after_waking_exactly_at_the_timeout(self):
        self.oversleep = 1
        with self.respond(processing()):
            with self.assertRaises(ExportTimeoutError):
                get_export_link("m", "l", timeout=6)
        self.assertEqual(self.request_times(), [0])

    def test_timeout_zero_does_not_poll(self):
        with self.respond(processing()):
            with self.assertRaises(ExportTimeoutError):
                get_export_link("m", "l", timeout=0)
        self.assertEqual(self.request_times(), [0])

    def test_rejects_an_invalid_timeout_before_exporting(self):
        for timeout in (-1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                with self.respond() as request:
                    with self.assertRaises(ValueError):
                        get_export_link("m", "l", timeout=timeout)
                request.assert_not_called()

    def test_a_stalled_poll_raises_the_export_timeout(self):
        for stall in (TimeoutError(), urllib.error.URLError(TimeoutError())):
            with self.subTest(stall=stall):
                with self.respond(processing(), stall):
                    with self.assertRaises(ExportTimeoutError) as raised:
                        get_export_link("m", "l")
                self.assertEqual(raised.exception.poll_endpoint, POLL_ENDPOINT)

    def test_other_poll_errors_pass_through(self):
        error = urllib.error.URLError("connection refused")
        with self.respond(processing(), error):
            with self.assertRaises(urllib.error.URLError) as raised:
                get_export_link("m", "l")
        self.assertIs(raised.exception, error)

    def test_export_errors_survive_pickling(self):
        for error in (
            ExportFailedError(POLL_ENDPOINT),
            ExportTimeoutError(POLL_ENDPOINT, 600),
        ):
            with self.subTest(error=type(error).__name__):
                copy = pickle.loads(pickle.dumps(error))
                self.assertEqual(copy.poll_endpoint, POLL_ENDPOINT)
                self.assertEqual(str(copy), str(error))


if __name__ == "__main__":
    unittest.main()
