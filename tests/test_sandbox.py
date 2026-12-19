"""A live round trip against the sandbox.

It runs only when RADIF_SANDBOX_KEY and RADIF_SANDBOX_RETURN_URL (https on
the test website's approved domain) are set; RADIF_SANDBOX_BASE_URL
overrides the sandbox address.
"""

from __future__ import annotations

import os
import unittest

import radif


@unittest.skipUnless(
    os.environ.get("RADIF_SANDBOX_KEY") and os.environ.get("RADIF_SANDBOX_RETURN_URL"),
    "RADIF_SANDBOX_KEY and RADIF_SANDBOX_RETURN_URL are not set",
)
class SandboxTest(unittest.TestCase):
    def test_create_read_and_cancel_a_payment(self) -> None:
        client = radif.Client(os.environ["RADIF_SANDBOX_KEY"], base_url=os.environ.get("RADIF_SANDBOX_BASE_URL"))
        order_id = "sdk-python-" + radif.new_idempotency_key()[:12]
        created = client.create_payment(
            radif.CreatePaymentParams(
                order_id=order_id,
                amount=10000,
                currency="IRT",
                return_url=os.environ["RADIF_SANDBOX_RETURN_URL"],
                description="radif-python sandbox test",
            ),
            radif.new_idempotency_key(),
        )
        self.assertEqual(created.order_id, order_id)
        self.assertEqual(client.get_payment(created.id).id, created.id)
        self.assertEqual(client.cancel_payment(created.id).state, "canceled")


if __name__ == "__main__":
    unittest.main()
