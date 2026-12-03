from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from jarvis.export import (
    all_export_markdown,
    config_dict,
    config_markdown,
    conversation_markdown,
    is_sensitive_key,
    last_exchange_markdown,
    message_markdown,
    sources_markdown,
)
from jarvis.links import SourceLink


class RedactionTests(unittest.TestCase):
    def test_sensitive_keys_are_recognised_without_masking_token_limits(self) -> None:
        self.assertTrue(is_sensitive_key("llm_api_key"))
        self.assertTrue(is_sensitive_key("openrouter_token"))
        self.assertTrue(is_sensitive_key("apiKey"))
        self.assertTrue(is_sensitive_key("db_password"))
        self.assertFalse(is_sensitive_key("max_output_tokens"))
        self.assertFalse(is_sensitive_key("max_prompt_tokens"))
        self.assertTrue(is_sensitive_key("ssh_private_key"))

    def test_nested_secrets_are_redacted(self) -> None:
        data = config_dict(
            {
                "llm_model": "openrouter/auto",
                "llm_api_key": "sk-or-secret",
                "max_output_tokens": 512,
                "nested": {
                    "access_token": "token",
                    "max_prompt_tokens": 3000,
                },
            }
        )
        self.assertEqual(data["llm_api_key"], "***")
        self.assertEqual(data["max_output_tokens"], 512)
        self.assertEqual(data["nested"]["access_token"], "***")
        self.assertEqual(data["nested"]["max_prompt_tokens"], 3000)
        self.assertNotIn("sk-or-secret", json.dumps(data))

    def test_empty_secret_is_not_replaced_by_a_fake_value(self) -> None:
        data = config_dict({"llm_api_key": "", "openrouter_token": None})
        self.assertEqual(data["llm_api_key"], "")
        self.assertEqual(data["openrouter_token"], "")

    def test_config_markdown_is_readable_json(self) -> None:
        text = config_markdown(
            {"llm_provider": "openrouter", "llm_api_key": "secret"}
        )
        self.assertTrue(text.startswith("```json\n"))
        self.assertIn('"llm_provider": "openrouter"', text)
        self.assertIn('"llm_api_key": "***"', text)
        self.assertNotIn("secret", text)


class ConversationExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.messages = [
            {"role": "system", "text": "outil : weather"},
            {
                "role": "user",
                "text": "Quel temps à Paris ?",
            },
            {
                "role": "assistant",
                "text": "Il fait beau.\nhttps://example.com/meteo",
                "sources": [
                    SourceLink(
                        label="example.com",
                        title="Météo Paris",
                        url="https://example.com/meteo",
                    )
                ],
            },
        ]

    def test_message_markdown_contains_role_and_sources(self) -> None:
        text = message_markdown(self.messages[2])
        self.assertIn("### Jarvis", text)
        self.assertIn("Il fait beau.", text)
        self.assertIn("[Météo Paris — example.com](https://example.com/meteo)", text)

    def test_conversation_markdown_keeps_order_and_system_messages(self) -> None:
        text = conversation_markdown(self.messages)
        self.assertLess(text.index("### Système"), text.index("### Utilisateur"))
        self.assertLess(text.index("### Utilisateur"), text.index("### Jarvis"))

    def test_last_exchange_ignores_previous_turns_and_system_noise(self) -> None:
        messages = [
            {"role": "user", "text": "ancien"},
            {"role": "assistant", "text": "ancienne réponse"},
            {"role": "system", "text": "outil : weather"},
            {"role": "user", "text": "nouveau"},
            {"role": "assistant", "text": "nouvelle réponse"},
        ]
        text = last_exchange_markdown(messages)
        self.assertIn("nouveau", text)
        self.assertIn("nouvelle réponse", text)
        self.assertNotIn("ancien", text)
        self.assertNotIn("outil : weather", text)

    def test_sources_are_deduplicated(self) -> None:
        duplicate = dict(self.messages[2])
        duplicate["sources"] = list(self.messages[2]["sources"])
        text = sources_markdown([self.messages[2], duplicate])
        self.assertEqual(text.count("https://example.com/meteo"), 1)

    def test_all_export_contains_conversation_config_and_no_secret(self) -> None:
        text = all_export_markdown(
            self.messages,
            {
                "llm_provider": "openrouter",
                "llm_model": "openrouter/auto",
                "llm_api_key": "sk-or-secret",
            },
            version="0.2.58",
            generated_at=datetime(2026, 11, 20, 12, 30, tzinfo=timezone.utc),
        )
        self.assertIn("# Jarvis — export complet", text)
        self.assertIn("- Version : 0.2.58", text)
        self.assertIn("- Fournisseur : openrouter", text)
        self.assertIn("## Configuration active", text)
        self.assertIn("## Conversation", text)
        self.assertIn("## Sources", text)
        self.assertNotIn("sk-or-secret", text)
        self.assertIn('"llm_api_key": "***"', text)

    def test_empty_conversation_still_has_a_placeholder(self) -> None:
        self.assertEqual(conversation_markdown([]), "_Aucun message._")
        self.assertEqual(last_exchange_markdown([]), "")


if __name__ == "__main__":
    unittest.main()
