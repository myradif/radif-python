"""The shared conformance kit: signatures, errors, payments, matching and environments."""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import unittest
from datetime import datetime, timezone

import radif

from .support import TEST_KEY, ScriptedAnswer, ScriptedServer, load_conformance

ERROR_CLASS_BY_KIND = {
    "authentication": radif.AuthenticationError,
    "permission": radif.PermissionDeniedError,
    "not_found": radif.NotFoundError,
    "conflict": radif.ConflictError,
    "validation": radif.ValidationError,
    "rate_limit": radif.RateLimitError,
    "server": radif.ServerError,
}


class SignatureConformanceTest(unittest.TestCase):
    def test_every_signature_case(self) -> None:
        kit = load_conformance("signatures.json")
        self.assertGreater(len(kit["cases"]), 0)
        for case in kit["cases"]:
            with self.subTest(case["name"]):
                verify = functools.partial(
                    radif.verify_message,
                    case["body"].encode("utf-8"),
                    case["header"],
                    kit["secret"],
                    tolerance_seconds=kit["tolerance_seconds"],
                    clock=functools.partial(float, case["now"]),
                )
                if case["expect"] == "valid":
                    event = verify()
                    message = json.loads(case["body"])
                    self.assertEqual(event.id, message["id"])
                    self.assertEqual(event.type, message["type"])
                    self.assertEqual(event.payment.id, message["data"]["id"])
                    self.assertEqual(event.payment.state, message["data"]["state"])
                else:
                    with self.assertRaises(radif.SignatureError) as refused:
                        verify()
                    self.assertEqual(refused.exception.code, "signature_" + case["expect"])

    def test_a_string_body_is_read_as_utf8(self) -> None:
        kit = load_conformance("signatures.json")
        persian_case = kit["cases"][1]
        event = radif.verify_message(
            persian_case["body"], persian_case["header"], kit["secret"], clock=lambda: persian_case["now"]
        )
        self.assertEqual(event.payment.description, "سفارش ۷۷")

    def test_a_non_ascii_signature_is_a_mismatch(self) -> None:
        kit = load_conformance("signatures.json")
        case = kit["cases"][0]
        with self.assertRaises(radif.SignatureError) as refused:
            radif.verify_message(case["body"], "t=1765792992,v1=ä", kit["secret"], clock=lambda: case["now"])
        self.assertEqual(refused.exception.code, "signature_mismatch")

    def test_a_huge_time_is_refused_as_a_signature_error_with_the_default_clock(self) -> None:
        kit = load_conformance("signatures.json")
        case = kit["cases"][0]
        for signed_at in ("9223372036854775807", "9" * 400, "9" * 5000):
            with self.subTest(len(signed_at)), self.assertRaises(radif.SignatureError):
                radif.verify_message(case["body"], f"t={signed_at},v1=00", kit["secret"])

    def test_a_verified_body_that_is_not_an_event_is_a_mismatch(self) -> None:
        secret = "rdf_sig_test"
        body = b'{"id":"x"}'
        signature = hmac.new(secret.encode(), b"1765792992." + body, hashlib.sha256).hexdigest()
        with self.assertRaises(radif.SignatureError) as refused:
            radif.verify_message(body, f"t=1765792992,v1={signature}", secret, clock=lambda: 1765792992)
        self.assertEqual((refused.exception.status, refused.exception.code), (0, "signature_mismatch"))

    def test_an_empty_secret_is_refused_before_anything_is_checked(self) -> None:
        body = b'{"id":"x"}'
        signature = hmac.new(b"", b"1765792992." + body, hashlib.sha256).hexdigest()
        with self.assertRaises(radif.SignatureError) as refused:
            radif.verify_message(body, f"t=1765792992,v1={signature}", "", clock=lambda: 1765792992)
        self.assertEqual((refused.exception.status, refused.exception.code), (0, "signature_secret_missing"))

    def test_any_matching_v1_verifies(self) -> None:
        kit = load_conformance("signatures.json")
        case = kit["cases"][0]
        header = case["header"].replace("t=", "v1=" + "0" * 64 + ",t=")
        event = radif.verify_message(case["body"], header, kit["secret"], clock=lambda: case["now"])
        self.assertEqual(event.type, "payment.paid")


class ErrorConformanceTest(unittest.TestCase):
    def test_every_error_case_raises_its_family_and_retries_only_the_retryable(self) -> None:
        kit = load_conformance("errors.json")
        self.assertGreater(len(kit["cases"]), 0)
        for case in kit["cases"]:
            with self.subTest(status=case["status"], code=case["code"]):
                body = case["raw_body"].encode("utf-8") if "raw_body" in case else json.dumps(case["body"]).encode()
                answers = [ScriptedAnswer(status=case["status"], body=body) for _ in range(3)]
                with ScriptedServer(answers) as server:
                    client = radif.Client(TEST_KEY, base_url=server.base_url)
                    client._sleep = lambda _seconds: None
                    with self.assertRaises(ERROR_CLASS_BY_KIND[case["kind"]]) as raised:
                        client.get_payment("6f0b2a8e-3c55-4d43-9a49-2d3f6a9a8a10")
                error = raised.exception
                self.assertEqual(error.status, case["status"])
                self.assertEqual(error.code, case["code"])
                self.assertEqual(len(server.requests), 3 if case["retryable"] else 1)
                expected_fields = case.get("body", {}).get("error", {}).get("fields", {})
                self.assertEqual(
                    {name: [(reason.code, reason.message) for reason in reasons] for name, reasons in error.fields.items()},
                    {name: [(reason["code"], reason["message"]) for reason in reasons] for name, reasons in expected_fields.items()},
                )


class PaymentConformanceTest(unittest.TestCase):
    def test_every_payment_body_parses(self) -> None:
        kit = load_conformance("payments.json")
        self.assertGreater(len(kit["payments"]), 0)
        for name, body in kit["payments"].items():
            with self.subTest(name):
                payment = radif.Payment.from_dict(body)
                self.assertEqual(payment.id, body["id"])
                self.assertEqual(payment.state, body["state"])
                self.assertEqual(payment.amount, body["amount"])
                self.assertEqual(payment.created_at, datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc))
                self.assertEqual(payment.created_at.utcoffset().total_seconds(), 0)

    def test_paid_payment_carries_its_paid_time_and_reference(self) -> None:
        payment = radif.Payment.from_dict(load_conformance("payments.json")["payments"]["paid"])
        self.assertEqual(payment.paid_at, datetime(2026, 12, 15, 10, 3, 11, tzinfo=timezone.utc))
        self.assertEqual(payment.reference, "R-20261215-000042")
        self.assertTrue(payment.is_final())

    def test_unknown_state_is_kept_and_not_final(self) -> None:
        payment = radif.Payment.from_dict(load_conformance("payments.json")["payments"]["unknown_state_and_fields"])
        self.assertEqual(payment.state, "on_hold")
        self.assertFalse(payment.is_final())


class MatchingConformanceTest(unittest.TestCase):
    def setUp(self) -> None:
        kit = load_conformance("matching.json")
        self.cases = kit["cases"]
        self.expected = radif.ExpectedPayment(
            payment_id=kit["expected"]["payment_id"],
            order_id=kit["expected"]["order_id"],
            amount=kit["expected"]["amount"],
            currency=kit["expected"]["currency"],
        )

    def test_every_case_on_the_decoded_json(self) -> None:
        self.assertGreater(len(self.cases), 0)
        for case in self.cases:
            with self.subTest(case["name"]):
                match = radif.match_payment(case["payment"], self.expected)
                self.assertEqual(match.verdict, case["verdict"])
                self.assertEqual(match.mismatched, case["mismatched"])

    def test_every_case_on_the_parsed_payment(self) -> None:
        for case in self.cases:
            with self.subTest(case["name"]):
                if case.get("wrong_type"):
                    with self.assertRaises(radif.InvalidBodyError):
                        radif.Payment.from_dict(case["payment"])
                    continue
                match = radif.match_payment(radif.Payment.from_dict(case["payment"]), self.expected)
                self.assertEqual(match.verdict, case["verdict"])
                self.assertEqual(match.mismatched, case["mismatched"])


if __name__ == "__main__":
    unittest.main()


class EnvironmentConformanceTest(unittest.TestCase):
    def test_the_addresses_match_the_kit(self) -> None:
        kit = load_conformance("environments.json")
        self.assertEqual(radif.PRODUCTION_BASE_URL, kit["production_base_url"])
        self.assertEqual(radif.SANDBOX_BASE_URL, kit["sandbox_base_url"])

    def test_every_environment_case(self) -> None:
        kit = load_conformance("environments.json")
        self.assertGreater(len(kit["cases"]), 0)
        for case in kit["cases"]:
            with self.subTest(case["name"]):
                options = {}
                if "given_base_url" in case:
                    options["base_url"] = case["given_base_url"]
                if "sandbox" in case:
                    options["sandbox"] = case["sandbox"]
                if "error" in case:
                    with self.assertRaises(radif.ConfigurationError) as raised:
                        radif.Client(case["api_key"], **options)
                    self.assertEqual((raised.exception.status, raised.exception.code), (0, case["error"]))
                    self.assertNotIn(case["api_key"], str(raised.exception))
                else:
                    self.assertEqual(radif.Client(case["api_key"], **options).base_url, case["base_url"])
