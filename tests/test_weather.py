from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from jarvis.config import Config
from jarvis.env import EnvInfo
from jarvis.tools import build_registry
from jarvis.tools.weather import WeatherService, WeatherTool


class _FakeOpenMeteo:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.urls.append(url)
        if "geocoding-api.open-meteo.com" in url:
            params = parse_qs(urlparse(url).query)
            name = (params.get("name") or [""])[0]
            if name.lower() != "paris":
                return {"results": []}
            return {
                "results": [
                    {
                        "name": "Paris",
                        "country": "France",
                        "admin1": "Île-de-France",
                        "latitude": 48.8566,
                        "longitude": 2.3522,
                        "timezone": "Europe/Paris",
                    }
                ]
            }
        if "api.open-meteo.com" in url:
            today = datetime.now().astimezone().date()
            dates = [(today + timedelta(days=i)).isoformat() for i in range(7)]
            return {
                "timezone": "Europe/Paris",
                "current": {
                    "time": f"{dates[0]}T12:00",
                    "temperature_2m": 14.2,
                    "relative_humidity_2m": 72,
                    "apparent_temperature": 13.1,
                    "precipitation": 0.0,
                    "weather_code": 0,
                    "wind_speed_10m": 12.4,
                },
                "daily": {
                    "time": dates,
                    "weather_code": [0, 2, 61, 3, 45, 80, 95],
                    "temperature_2m_max": [15, 16, 13, 12, 10, 14, 17],
                    "temperature_2m_min": [7, 8, 6, 5, 4, 9, 11],
                    "precipitation_probability_max": [5, 10, 80, 20, 15, 60, 40],
                    "precipitation_sum": [0, 0, 4, 0, 0, 2, 1],
                    "wind_speed_10m_max": [12, 14, 20, 10, 8, 18, 25],
                },
            }
        return {}


class WeatherServiceTests(unittest.TestCase):
    def test_current_weather_is_live_and_explicit(self) -> None:
        fake = _FakeOpenMeteo()
        service = WeatherService(
            Config(weather_ttl_seconds=0),
            fetcher=fake,
        )
        payload = service.current("Paris")
        self.assertEqual(payload["action"], "current")
        self.assertTrue(payload["is_live"])
        self.assertEqual(payload["source"], "Open-Meteo")
        self.assertEqual(payload["weather"]["temperature_c"], 14.2)
        self.assertIn("Paris", payload["answer"])
        self.assertIn("14.2 °C", payload["answer"])
        self.assertEqual(len(fake.urls), 2)

    def test_forecast_returns_requested_days(self) -> None:
        service = WeatherService(
            Config(weather_ttl_seconds=0),
            fetcher=_FakeOpenMeteo(),
        )
        payload = service.forecast("Paris", days=2)
        self.assertEqual(payload["action"], "forecast")
        self.assertEqual(len(payload["forecast"]), 2)
        self.assertIn("Prévisions à Paris", payload["answer"])
        self.assertIn("pluie", payload["answer"])

    def test_current_date_future_uses_forecast(self) -> None:
        service = WeatherService(
            Config(weather_ttl_seconds=0),
            fetcher=_FakeOpenMeteo(),
        )
        payload = service.current("Paris", date_text="demain")
        self.assertEqual(payload["action"], "forecast")
        self.assertEqual(len(payload["forecast"]), 1)

    def test_past_date_is_refused(self) -> None:
        service = WeatherService(
            Config(weather_ttl_seconds=0),
            fetcher=_FakeOpenMeteo(),
        )
        with self.assertRaises(Exception):
            service.current("Paris", date_text="2000-01-01")

    def test_short_cache_avoids_repeated_calls(self) -> None:
        fake = _FakeOpenMeteo()
        service = WeatherService(
            Config(weather_ttl_seconds=600),
            fetcher=fake,
        )
        first = service.current("Paris")
        second = service.current("Paris")
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(len(fake.urls), 2)


class WeatherToolTests(unittest.TestCase):
    def test_tool_formats_real_weather(self) -> None:
        tool = WeatherTool(
            Config(weather_ttl_seconds=0),
            service=WeatherService(
                Config(weather_ttl_seconds=0),
                fetcher=_FakeOpenMeteo(),
            ),
        )
        result = tool.execute({"action": "current", "location": "Paris"})
        self.assertEqual(result["outcome"], "ok")
        self.assertTrue(result["is_live"])
        self.assertIn("Paris", result["answer"])

    def test_missing_location_asks_for_city(self) -> None:
        tool = WeatherTool(Config())
        result = tool.execute({"action": "current"})
        self.assertEqual(result["outcome"], "needs_location")
        self.assertTrue(result["needs_location"])
        self.assertIn("ville", result["answer"])
        self.assertNotIn("error", result)

    def test_unknown_location_is_an_error(self) -> None:
        tool = WeatherTool(
            Config(weather_ttl_seconds=0),
            service=WeatherService(
                Config(weather_ttl_seconds=0),
                fetcher=_FakeOpenMeteo(),
            ),
        )
        result = tool.execute({"location": "VilleInconnue"})
        self.assertEqual(result["outcome"], "error")
        self.assertIn("introuvable", result["error"])

    def test_tool_is_read_only(self) -> None:
        tool = WeatherTool(Config())
        risk, _reason = tool.risk({"location": "Paris"})
        self.assertEqual(risk, "safe")


class WeatherRegistryTests(unittest.TestCase):
    def test_weather_is_registered_by_default(self) -> None:
        cfg = Config()
        registry = build_registry(cfg, EnvInfo.desktop())
        self.assertIn("weather", registry.names())

    def test_weather_can_be_disabled(self) -> None:
        cfg = Config(weather_enabled=False)
        registry = build_registry(cfg, EnvInfo.desktop())
        self.assertNotIn("weather", registry.names())


if __name__ == "__main__":
    unittest.main()


class WeatherAgentTests(unittest.TestCase):
    def test_memory_path_answers_without_llm(self) -> None:
        from jarvis.agent import Agent
        from jarvis.composite_memory import CompositeMemory
        from jarvis.safety import Safety
        from jarvis.tools import Tool, ToolRegistry

        class NoLLM:
            backend = "fake"

            def __init__(self) -> None:
                self.calls = 0

            def complete(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("le LLM ne doit pas être appelé")

        cfg = Config(
            memory_file=":memory:",
            facts_file=":memory:",
            response_verification=False,
                        weather_ttl_seconds=0,
        )
        memory = CompositeMemory(":memory:")
        self.addCleanup(memory.close)
        tool = WeatherTool(
            cfg,
            service=WeatherService(cfg, fetcher=_FakeOpenMeteo()),
        )
        registry = ToolRegistry()
        registry.register(
            Tool(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters,
                risk=tool.risk,
                execute=tool.execute,
            )
        )
        client = NoLLM()
        agent = Agent(
            cfg,
            client,
            registry,
            Safety(cfg),
            EnvInfo.desktop(),
            composite=memory,
        )
        answer = agent.run_turn("météo à Paris")
        self.assertIn("Paris", answer)
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")

        forecast = agent.run_turn("météo à Paris demain")
        self.assertIn("Paris", forecast)
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["kind"], "memory")

    def test_source_failure_is_explicit_without_llm(self) -> None:
        from jarvis.agent import Agent
        from jarvis.composite_memory import CompositeMemory
        from jarvis.safety import Safety
        from jarvis.tools import Tool, ToolRegistry

        class NoLLM:
            backend = "fake"

            def __init__(self) -> None:
                self.calls = 0

            def complete(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("le LLM ne doit pas être appelé")

        def fail(url: str, timeout: float):
            raise RuntimeError("réseau coupé")

        cfg = Config(
            memory_file=":memory:",
            facts_file=":memory:",
            response_verification=False,
                        weather_ttl_seconds=0,
        )
        memory = CompositeMemory(":memory:")
        self.addCleanup(memory.close)
        tool = WeatherTool(
            cfg,
            service=WeatherService(cfg, fetcher=fail),
        )
        registry = ToolRegistry()
        registry.register(
            Tool(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters,
                risk=tool.risk,
                execute=tool.execute,
            )
        )
        client = NoLLM()
        agent = Agent(
            cfg,
            client,
            registry,
            Safety(cfg),
            EnvInfo.desktop(),
            composite=memory,
        )
        answer = agent.run_turn("météo à Paris")
        self.assertTrue(answer.startswith("Je ne sais pas"))
        self.assertIn("météo", answer)
        self.assertEqual(client.calls, 0)
        self.assertEqual(agent.last_meta["stage"], "memory_source_error")


@unittest.skipUnless(
    os.environ.get("JARVIS_LIVE_TESTS") == "1",
    "test live Open-Meteo désactivé (JARVIS_LIVE_TESTS=1 pour l'activer)",
)
class WeatherLiveTests(unittest.TestCase):
    def test_live_open_meteo(self) -> None:
        tool = WeatherTool(Config(weather_ttl_seconds=0))
        result = tool.execute({"action": "current", "location": "Paris"})
        self.assertEqual(result.get("outcome"), "ok")
        self.assertEqual(result.get("source"), "Open-Meteo")
        self.assertTrue(result.get("is_live"))
        self.assertIn("Paris", result.get("answer", ""))
