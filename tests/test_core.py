"""Core pin regression tests."""

import unittest

from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    W3_CORE_COMMIT,
    W3_CORE_TAG,
)


class CorePinTests(unittest.TestCase):
    def test_current_core_pin(self) -> None:
        self.assertEqual(CORE_TAG, "v0.1.1-alpha.2")
        self.assertEqual(
            CORE_COMMIT, "7c8812ad4e3027c4176538f66d07e3e0ebdb33b7"
        )

    def test_w3_kits_stay_on_qualified_core(self) -> None:
        self.assertEqual(W3_CORE_TAG, "v0.1.0")
        self.assertEqual(
            W3_CORE_COMMIT, "923214f2616c45e850d37b888d596a8f38abae88"
        )


if __name__ == "__main__":
    unittest.main()
