from __future__ import annotations

import unittest

from jarvis.toolset import (
    detect_groups,
    select_groups,
    tool_names_for_groups,
)


class ToolsetDetectionTests(unittest.TestCase):
    def test_news_group_is_detected(self) -> None:
        self.assertEqual(detect_groups("lis les actualités"), ("news",))
        self.assertEqual(
            detect_groups("les dernières news sur l'élection"), ("news",)
        )

    def test_device_request_is_not_news(self) -> None:
        self.assertEqual(detect_groups("où en est la batterie ?"), ("phone",))

    def test_avion_object_does_not_enable_phone_tool(self) -> None:
        self.assertEqual(detect_groups("quel est le prix d'un avion ?"), ())
        self.assertEqual(detect_groups("décris un avion"), ())

    def test_airplane_mode_still_enables_phone_tool(self) -> None:
        self.assertEqual(detect_groups("active le mode avion"), ("phone",))

    def test_groups_are_ordered_by_catalogue(self) -> None:
        text = "lis mes SMS puis la météo"
        self.assertEqual(detect_groups(text), ("weather", "sms"))

    def test_followup_keeps_previous_group_once(self) -> None:
        self.assertEqual(
            select_groups("et demain ?", previous=("weather",)),
            ("weather",),
        )
        self.assertEqual(
            select_groups("bonjour", previous=("weather",)),
            (),
        )

    def test_sms_send_with_envoi_variant_uses_phone(self) -> None:
        self.assertEqual(
            detect_groups(
                "envoi un sms a gilles et dis lui que je serais en retard"
            ),
            ("phone", "contacts"),
        )
        self.assertEqual(
            detect_groups("envoi un message a gilles"),
            ("phone", "contacts"),
        )
        self.assertEqual(
            detect_groups("appelle Josette et dis-lui que je serai en retard"),
            ("phone", "contacts"),
        )

    def test_knowledge_and_search_groups_are_detected(self) -> None:
        self.assertEqual(
            detect_groups("quelle est la capitale de la France ?"),
            ("knowledge", "search"),
        )
        self.assertEqual(
            detect_groups("cherche sur internet la capitale de la France"),
            ("knowledge", "search"),
        )

    def test_tool_names_are_filtered_by_registry(self) -> None:
        self.assertEqual(
            tool_names_for_groups(("phone", "news"), ["phone"]),
            ("phone",),
        )


if __name__ == "__main__":
    unittest.main()
