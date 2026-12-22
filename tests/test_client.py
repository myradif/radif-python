"""The client's HTTP behaviour against a local server, and its configuration."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime, timezone
from typing import Any, List

import radif
from radif._payment import parse_timestamp

from .support import PAYMENT_BODY, TEST_KEY, ScriptedAnswer, ScriptedServer

ORDER = radif.CreatePaymentParams(
    order_id="1042", amount=1250000, currency="IRR", return_url="https://shop.example/radif/return?order=1042"
)


def idempotency_keys(server: ScriptedServer) -> List[str]:
    return [request.headers["Idempotency-Key"] for request in server.requests]


def quiet_client(server: ScriptedServer, **options: Any) -> "tuple[radif.Client, List[float]]":
    client = radif.Client(TEST_KEY, base_url=server.base_url, **options)
    waits: List[float] = []
    client._sleep = waits.append
    client._random = lambda: 0.0
    return client, waits


class HeadersTest(unittest.TestCase):
    def test_every_call_sends_the_auth_and_identity_headers(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment()]) as server:
            client, _ = quiet_client(server)
            client.get_payment(PAYMENT_BODY["id"])
        headers = server.requests[0].headers
        self.assertEqual(server.requests[0].method, "GET")
        self.assertEqual(headers["Authorization"], f"Bearer {TEST_KEY}")
        self.assertEqual(headers["Accept"], "application/json")
        self.assertEqual(headers["Accept-Language"], "en")
        self.assertRegex(headers["User-Agent"], r"^radif-python/1\.1\.0 \([A-Za-z]+ \d+\.\d+\.\d+.*\)$")
        self.assertNotIn("Idempotency-Key", headers)

    def test_create_sends_json_and_the_idempotency_key(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment(201)]) as server:
            client, _ = quiet_client(server)
            payment = client.create_payment(ORDER, "order-1042-attempt-1")
        request = server.requests[0]
        self.assertEqual((request.method, request.path), ("POST", "/api/v1/shop/payments"))
        self.assertEqual(request.headers["Content-Type"], "application/json")
        self.assertEqual(request.headers["Idempotency-Key"], "order-1042-attempt-1")
        self.assertEqual(
            json.loads(request.body),
            {"order_id": "1042", "amount": 1250000, "currency": "IRR", "return_url": ORDER.return_url},
        )
        self.assertEqual(payment.checkout_url, PAYMENT_BODY["checkout_url"])

    def test_create_sends_the_description_when_given(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment(201)]) as server:
            client, _ = quiet_client(server)
            order = radif.CreatePaymentParams("1042", 50000, "IRT", "https://shop.example/r", description="سفارش ۷۷")
            client.create_payment(order, radif.new_idempotency_key())
        self.assertEqual(json.loads(server.requests[0].body)["description"], "سفارش ۷۷")

    def test_create_refuses_a_malformed_idempotency_key_before_any_request(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment(201)]) as server:
            client, _ = quiet_client(server)
            for key in ("", "short", "x" * 65, "has space1", "ünicode-key"):
                with self.subTest(key), self.assertRaises(radif.ValidationError) as raised:
                    client.create_payment(ORDER, key)
                self.assertEqual((raised.exception.status, raised.exception.code), (0, "idempotency_key_invalid"))
            client.create_payment(ORDER, "Order_1042-a")
        self.assertEqual(len(server.requests), 1)


class PathTest(unittest.TestCase):
    def test_the_id_is_escaped_as_one_path_segment(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment(), ScriptedAnswer.payment(state="canceled")]) as server:
            client, _ = quiet_client(server)
            client.get_payment("a/b c?#")
            canceled = client.cancel_payment("a/b c?#")
        self.assertEqual(server.requests[0].path, "/api/v1/shop/payments/a%2Fb%20c%3F%23")
        self.assertEqual(server.requests[1].method, "POST")
        self.assertEqual(server.requests[1].path, "/api/v1/shop/payments/a%2Fb%20c%3F%23/cancel")
        self.assertEqual(canceled.state, "canceled")


class PaymentIdTest(unittest.TestCase):
    def test_an_empty_or_dot_id_is_refused_before_any_request(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment()]) as server:
            client, _ = quiet_client(server)
            for payment_id in ("", ".", ".."):
                for call in (client.get_payment, client.cancel_payment):
                    with self.subTest(payment_id=payment_id, call=call.__name__):
                        with self.assertRaises(radif.ValidationError) as raised:
                            call(payment_id)
                        self.assertEqual((raised.exception.status, raised.exception.code), (0, "payment_id_invalid"))
        self.assertEqual(server.requests, [])


class RedirectTest(unittest.TestCase):
    def test_a_redirect_is_not_followed_and_the_key_stays_home(self) -> None:
        with ScriptedServer([ScriptedAnswer.payment()]) as elsewhere:
            target = elsewhere.base_url + "/shop/payments/" + PAYMENT_BODY["id"]
            with ScriptedServer([ScriptedAnswer.redirect(target)]) as server:
                client, waits = quiet_client(server)
                with self.assertRaises(radif.RadifError) as raised:
                    client.get_payment(PAYMENT_BODY["id"])
        self.assertIs(type(raised.exception), radif.RadifError)
        self.assertEqual((raised.exception.status, raised.exception.code), (302, "unknown"))
        self.assertEqual((len(server.requests), waits), (1, []))
        self.assertEqual(elsewhere.requests, [])


class RetryTest(unittest.TestCase):
    def test_a_503_whose_body_is_cut_off_is_retried_and_ends_as_connection_failed(self) -> None:
        with ScriptedServer([ScriptedAnswer.cut_off(503) for _ in range(3)]) as server:
            client, _ = quiet_client(server)
            with self.assertRaises(radif.APIConnectionError) as raised:
                client.create_payment(ORDER, "same-key-0004")
        self.assertEqual(raised.exception.code, "connection_failed")
        self.assertEqual(idempotency_keys(server), ["same-key-0004"] * 3)

    def test_a_2xx_whose_body_is_cut_off_is_retried(self) -> None:
        with ScriptedServer([ScriptedAnswer.cut_off(200), ScriptedAnswer.cut_off(200), ScriptedAnswer.cut_off(201)]) as server:
            client, _ = quiet_client(server)
            with self.assertRaises(radif.APIConnectionError):
                client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual(len(server.requests), 3)

    def test_a_cut_off_body_then_an_answer_succeeds(self) -> None:
        with ScriptedServer([ScriptedAnswer.cut_off(503), ScriptedAnswer.payment()]) as server:
            client, _ = quiet_client(server)
            self.assertEqual(client.get_payment(PAYMENT_BODY["id"]).id, PAYMENT_BODY["id"])
        self.assertEqual(len(server.requests), 2)

    def test_create_retries_a_503_with_the_same_key(self) -> None:
        busy = ScriptedAnswer(status=503, body=b'{"error":{"code":"service_busy","message":"busy"}}')
        with ScriptedServer([busy, ScriptedAnswer.payment(201)]) as server:
            client, waits = quiet_client(server)
            client.create_payment(ORDER, "same-key-0001")
        self.assertEqual([request.headers["Idempotency-Key"] for request in server.requests], ["same-key-0001"] * 2)
        self.assertEqual(waits, [0.5])

    def test_create_retries_a_dropped_connection_with_the_same_key(self) -> None:
        with ScriptedServer([ScriptedAnswer.dropped(), ScriptedAnswer.payment(201)]) as server:
            client, _ = quiet_client(server)
            payment = client.create_payment(ORDER, "same-key-0002")
        self.assertEqual([request.headers["Idempotency-Key"] for request in server.requests], ["same-key-0002"] * 2)
        self.assertEqual(payment.id, PAYMENT_BODY["id"])

    def test_a_timeout_is_retried(self) -> None:
        with ScriptedServer([ScriptedAnswer.stalled(1.5), ScriptedAnswer.payment()]) as server:
            client, _ = quiet_client(server, timeout=0.5)
            client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual(len(server.requests), 2)

    def test_the_waits_are_half_a_second_then_one_second_with_up_to_a_quarter_jitter(self) -> None:
        answers = [ScriptedAnswer(status=502), ScriptedAnswer(status=504), ScriptedAnswer.payment()]
        with ScriptedServer(answers) as server:
            client, waits = quiet_client(server)
            client._random = lambda: 1.0
            client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual(waits, [0.625, 1.25])

    def test_connection_failures_give_up_after_max_retries_saying_the_outcome_is_unknown(self) -> None:
        with ScriptedServer([ScriptedAnswer.dropped() for _ in range(3)]) as server:
            client, waits = quiet_client(server)
            with self.assertRaises(radif.APIConnectionError) as raised:
                client.create_payment(ORDER, "same-key-0003")
        self.assertEqual(len(server.requests), 3)
        self.assertEqual(waits, [0.5, 1.0])
        self.assertEqual((raised.exception.status, raised.exception.code), (0, "connection_failed"))
        self.assertIn("same idempotency key", raised.exception.message)
        self.assertNotIn(TEST_KEY, str(raised.exception))

    def test_max_retries_zero_sends_once(self) -> None:
        with ScriptedServer([ScriptedAnswer(status=503)]) as server:
            client, _ = quiet_client(server, max_retries=0)
            with self.assertRaises(radif.ServerError):
                client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual(len(server.requests), 1)

    def test_a_4xx_other_than_429_is_not_retried(self) -> None:
        not_found = ScriptedAnswer(status=404, body=b'{"error":{"code":"not_found","message":"resource not found"}}')
        with ScriptedServer([not_found, ScriptedAnswer.payment()]) as server:
            client, waits = quiet_client(server)
            with self.assertRaises(radif.NotFoundError):
                client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual((len(server.requests), waits), (1, []))


class AnswerTest(unittest.TestCase):
    def test_a_status_without_a_family_raises_the_base_error(self) -> None:
        with ScriptedServer([ScriptedAnswer(status=405, body=b"")]) as server:
            client, _ = quiet_client(server)
            with self.assertRaises(radif.RadifError) as raised:
                client.get_payment(PAYMENT_BODY["id"])
        self.assertIs(type(raised.exception), radif.RadifError)
        self.assertEqual((raised.exception.status, raised.exception.code), (405, "unknown"))

    def test_json_without_an_error_code_is_unknown(self) -> None:
        with ScriptedServer([ScriptedAnswer(status=409, body=b'{"message":"no"}')]) as server:
            client, _ = quiet_client(server)
            with self.assertRaises(radif.ConflictError) as raised:
                client.get_payment(PAYMENT_BODY["id"])
        self.assertEqual(raised.exception.code, "unknown")

    def test_a_2xx_that_is_not_a_payment_raises_the_base_error_as_an_invalid_response(self) -> None:
        for body in (json.dumps({**PAYMENT_BODY, "amount": "1250000"}).encode(), b"<html>ok</html>"):
            with self.subTest(body[:20]), ScriptedServer([ScriptedAnswer(status=200, body=body)]) as server:
                client, _ = quiet_client(server)
                with self.assertRaises(radif.RadifError) as raised:
                    client.get_payment(PAYMENT_BODY["id"])
            self.assertIs(type(raised.exception), radif.RadifError)
            self.assertEqual((raised.exception.status, raised.exception.code), (0, "invalid_response"))


class ConfigurationTest(unittest.TestCase):
    def test_a_test_key_defaults_to_the_sandbox(self) -> None:
        self.assertEqual(radif.Client(TEST_KEY).base_url, "https://api-stage.radif.me/api/v1")

    def test_a_live_key_defaults_to_production(self) -> None:
        self.assertEqual(radif.Client("rdf_live_" + "A" * 43).base_url, "https://api.myradif.com/api/v1")

    def test_a_live_key_in_the_sandbox_names_the_fix_without_the_key(self) -> None:
        key = "rdf_live_" + "A" * 43
        with self.assertRaises(radif.ConfigurationError) as raised:
            radif.Client(key, sandbox=True)
        self.assertIn("drop sandbox=True", raised.exception.message)
        self.assertNotIn(key, raised.exception.message)
        self.assertEqual((raised.exception.status, raised.exception.code), (0, "configuration"))

    def test_a_live_key_with_a_base_url_is_accepted(self) -> None:
        client = radif.Client("rdf_live_" + "A" * 43, base_url="https://api.example/api/v1/")
        self.assertEqual(client.base_url, "https://api.example/api/v1")

    def test_a_malformed_key_is_refused_without_echoing_it(self) -> None:
        for key in ("", "sk_live_abc", "rdf_sig_abc", "rdf_test_", TEST_KEY + "\n", TEST_KEY + "\r", TEST_KEY + " ", "rdf_test_a b"):
            with self.subTest(repr(key)), self.assertRaises(radif.ConfigurationError) as raised:
                radif.Client(key, base_url="http://127.0.0.1:1/api/v1")
            self.assertEqual((raised.exception.status, raised.exception.code), (0, "configuration"))
            if len(key.strip()) > len(radif.TEST_KEY_PREFIX):
                self.assertNotIn(key.strip(), str(raised.exception))
                self.assertNotIn(key.strip(), repr(raised.exception))

    def test_a_timeout_of_zero_or_less_is_refused(self) -> None:
        for timeout in (0, -1, 0.0):
            with self.subTest(timeout), self.assertRaises(radif.ConfigurationError) as raised:
                radif.Client(TEST_KEY, timeout=timeout)
            self.assertEqual(raised.exception.code, "configuration")

    def test_the_key_never_shows_in_the_repr(self) -> None:
        self.assertNotIn(TEST_KEY, repr(radif.Client(TEST_KEY)))


class HelpersTest(unittest.TestCase):
    def test_new_idempotency_key_is_32_random_alphanumerics(self) -> None:
        keys = {radif.new_idempotency_key() for _ in range(50)}
        self.assertEqual(len(keys), 50)
        for key in keys:
            self.assertRegex(key, re.compile(r"^[A-Za-z0-9]{32}$"))

    def test_timestamps_with_nanoseconds_and_an_offset_become_utc(self) -> None:
        self.assertEqual(
            parse_timestamp("2026-12-15T13:30:00.123456789+03:30"),
            datetime(2026, 12, 15, 10, 0, 0, 123456, tzinfo=timezone.utc),
        )

    def test_a_malformed_timestamp_is_refused(self) -> None:
        for text in ("2026-12-15", "2026-13-15T10:00:00Z", "2026-12-15T10:00:00"):
            with self.subTest(text), self.assertRaises(radif.InvalidBodyError):
                parse_timestamp(text)


if __name__ == "__main__":
    unittest.main()
