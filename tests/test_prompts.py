from __future__ import annotations

import unittest

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.prompts import build_system_prompt
from jarvis.responses import phone_read_actions
from jarvis.tools import build_registry


class PromptNetworkTests(unittest.TestCase):
    def test_mobile_network_answer_rule_is_explicit(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        prompt = build_system_prompt(cfg, env, build_registry(cfg, env))
        self.assertIn("wifi_connected=false", prompt)
        self.assertIn("IP du réseau actif", prompt)
        self.assertIn("sans répondre « Je ne sais pas »", prompt)

    def test_content_search_does_not_reuse_a_previous_listing(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        prompt = build_system_prompt(cfg, env, build_registry(cfg, env))
        self.assertIn("recherche de contenu", prompt)
        self.assertIn("ne réutilise pas une liste", prompt)

    def test_local_prompt_is_shorter_and_keeps_tool_priority(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        registry = build_registry(cfg, env)
        full = build_system_prompt(
            cfg, env, registry, tool_names=("phone",), compact=False
        )
        compact = build_system_prompt(
            cfg, env, registry, tool_names=("phone",), compact=True
        )
        self.assertLess(len(compact), len(full))
        self.assertIn("RÈGLE PRIORITAIRE", compact)
        self.assertIn("Batterie et Wi-Fi", compact)
        self.assertIn("Alimentation et position", compact)
        self.assertIn("wifi_connected=false", compact)
        self.assertIn("appelle tous les outils nécessaires", compact)
        self.assertIn("n'ajoute pas d'action non demandée", compact)
        self.assertIn("Appelle N et dis-lui X", full)
        self.assertIn("Appelle N et dis-lui X", compact)

    def test_contact_name_is_resolved_before_phone_action(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        registry = build_registry(cfg, env)
        full = build_system_prompt(
            cfg,
            env,
            registry,
            tool_names=("phone", "contacts"),
            compact=False,
        )
        compact = build_system_prompt(
            cfg,
            env,
            registry,
            tool_names=("phone", "contacts"),
            compact=True,
        )
        for prompt in (full, compact):
            self.assertIn("contacts action=search query=<nom>", prompt)
            self.assertIn("phone action=call", prompt)
            self.assertIn("Ne passe jamais un nom à phone", prompt)

    def test_minimal_phone_prompt_is_shorter_and_read_only(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        registry = build_registry(cfg, env)
        compact = build_system_prompt(
            cfg, env, registry, tool_names=("phone",), compact=True
        )
        minimal = build_system_prompt(
            cfg,
            env,
            registry,
            tool_names=("phone",),
            compact=True,
            minimal=True,
        )
        self.assertLess(len(minimal), len(compact))
        self.assertIn("action=battery", minimal)
        self.assertIn("action=wifi", minimal)
        self.assertIn("action=location", minimal)
        self.assertIn("plusieurs appels", minimal)
        self.assertNotIn("action=sms", minimal)

    def test_minimal_prompt_falls_back_for_other_tools(self) -> None:
        cfg = Config()
        env = EnvInfo.detect()
        registry = build_registry(cfg, env)
        compact = build_system_prompt(
            cfg, env, registry, tool_names=("phone", "files"), compact=True
        )
        minimal = build_system_prompt(
            cfg,
            env,
            registry,
            tool_names=("phone", "files"),
            compact=True,
            minimal=True,
        )
        self.assertEqual(minimal, compact)
        self.assertIn("RÈGLE PRIORITAIRE", minimal)


class PhoneReadIntentTests(unittest.TestCase):
    def test_multiple_reads_are_detected(self) -> None:
        self.assertEqual(
            phone_read_actions("batterie et wifi"),
            ("battery", "wifi"),
        )
        self.assertEqual(
            phone_read_actions("alimentation et position"),
            ("battery", "location"),
        )

    def test_non_read_actions_disable_minimal_profile(self) -> None:
        self.assertEqual(phone_read_actions("envoie un SMS"), ())
        self.assertEqual(phone_read_actions("allume la torche"), ())
        self.assertEqual(phone_read_actions("batterie et torche"), ())
        self.assertEqual(phone_read_actions("ouvre YouTube"), ())

    def test_no_phone_read_returns_empty(self) -> None:
        self.assertEqual(phone_read_actions("quelle heure est-il ?"), ())


if __name__ == "__main__":
    unittest.main()
