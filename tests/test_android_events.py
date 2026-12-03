from __future__ import annotations

import unittest

from jarvis.platforms.android_events import PersonalDataEventBridge


class AndroidEventBridgeTests(unittest.TestCase):
    def test_bridge_is_inactive_without_android(self) -> None:
        events: list[str] = []
        bridge = PersonalDataEventBridge(events.append)
        self.assertFalse(bridge.start())
        self.assertFalse(bridge.active)
        self.assertTrue(bridge.last_error)
        bridge.stop()
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
