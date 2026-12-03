from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.config import Config
from jarvis.safety import CONFIRM, DANGER, DENIED, SAFE
from jarvis.tools.files import FileTool
from jarvis.tools.saf import SafError, SafStorage, normalize_saf_path


class FakeSaf:
    configured = True

    def __init__(self):
        self.calls = []

    def list(self, path):
        self.calls.append(("list", path))
        return {"path": path, "count": 1, "entries": [{"name": "note.txt"}]}

    def read(self, path):
        self.calls.append(("read", path))
        return {"path": path, "content": "bonjour"}

    def write(self, path, content):
        self.calls.append(("write", path, content))
        return {"path": path, "written": True}

    def delete(self, path):
        self.calls.append(("delete", path))
        return {"path": path, "deleted": True}

    def mkdir(self, path):
        self.calls.append(("mkdir", path))
        return {"path": path, "created": True}


def _cfg(tmp: str) -> Config:
    return Config(
                file_roots=[tmp],
        audit_log=str(Path(tmp) / "audit.log"),
        history_file=str(Path(tmp) / "history"),
    )


class SafPathTests(unittest.TestCase):
    def test_normalize_accepts_relative_and_absolute_forms(self) -> None:
        self.assertEqual(normalize_saf_path("saf:/Documents/note.txt"), ["Documents", "note.txt"])
        self.assertEqual(normalize_saf_path("saf:Documents/note.txt"), ["Documents", "note.txt"])
        self.assertEqual(normalize_saf_path("saf:/"), [])
        self.assertEqual(normalize_saf_path("saf:/Documents%20perso"), ["Documents perso"])

    def test_normalize_rejects_traversal(self) -> None:
        for value in ("saf:/../secret", "saf:/Documents/../../x", "saf:/a//b"):
            with self.subTest(value=value):
                with self.assertRaises(SafError):
                    normalize_saf_path(value)


class _FakeIntent:
    ACTION_OPEN_DOCUMENT_TREE = "android.intent.action.OPEN_DOCUMENT_TREE"
    FLAG_GRANT_READ_URI_PERMISSION = 1
    FLAG_GRANT_WRITE_URI_PERMISSION = 2
    FLAG_GRANT_PERSISTABLE_URI_PERMISSION = 4
    FLAG_GRANT_PREFIX_URI_PERMISSION = 8

    def __init__(self, action: str) -> None:
        self.action = action
        self.flags = 0

    def addFlags(self, flags: int) -> None:
        self.flags |= flags


class _FakeActivity:
    def __init__(self) -> None:
        self.calls = []

    def startActivityForResult(self, intent: _FakeIntent, request_code: int) -> None:
        self.calls.append((intent, request_code))


class _FakeActivityModule(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("android.activity")
        self.events = []

    def unbind(self, **kwargs) -> None:
        self.events.append(("unbind", kwargs))

    def bind(self, **kwargs) -> None:
        self.events.append(("bind", kwargs))


class _FakeJnius(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("jnius")

    def autoclass(self, name: str):
        if name == "android.content.Intent":
            return _FakeIntent
        raise AssertionError(name)


class SafRequestTreeThreadingTests(unittest.TestCase):
    def test_listener_is_bound_on_the_ui_thread_callback(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = _cfg(tmp.name)
        saf = SafStorage(cfg, tmp.name)
        activity = _FakeActivityModule()
        m_activity = _FakeActivity()
        scheduled = []
        android = types.ModuleType("android")
        android.mActivity = m_activity
        android.activity = activity
        runnable = types.ModuleType("android.runnable")

        def run_on_ui_thread(func):
            scheduled.append(func)
            return lambda: None

        runnable.run_on_ui_thread = run_on_ui_thread
        android.runnable = runnable
        jnius = _FakeJnius()

        with patch.dict(
            sys.modules,
            {
                "android": android,
                "android.activity": activity,
                "android.runnable": runnable,
                "jnius": jnius,
            },
        ):
            result = saf.request_tree()

        self.assertTrue(result["started"])
        self.assertEqual(activity.events, [])
        self.assertEqual(m_activity.calls, [])
        self.assertEqual(len(scheduled), 1)

        scheduled[0]()

        self.assertEqual([event[0] for event in activity.events], ["unbind", "bind"])
        self.assertEqual(len(m_activity.calls), 1)
        self.assertEqual(m_activity.calls[0][1], SafStorage.REQUEST_CODE)


class SafFileToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = _cfg(self.tmp.name)
        self.saf = FakeSaf()
        self.tool = FileTool(self.cfg, saf=self.saf)

    def test_read_list_write_delete_and_mkdir_route_to_saf(self) -> None:
        self.assertEqual(self.tool.execute({"action": "read", "path": "saf:/note.txt"})["content"], "bonjour")
        self.assertEqual(self.tool.execute({"action": "list", "path": "saf:/Documents"})["count"], 1)
        self.assertTrue(self.tool.execute({"action": "write", "path": "saf:/note.txt", "content": "x"})["written"])
        self.assertTrue(self.tool.execute({"action": "delete", "path": "saf:/note.txt"})["deleted"])
        self.assertTrue(self.tool.execute({"action": "mkdir", "path": "saf:/Documents"})["created"])
        self.assertEqual([call[0] for call in self.saf.calls], ["read", "list", "write", "delete", "mkdir"])

    def test_saf_risk_levels(self) -> None:
        self.assertEqual(self.tool.risk({"action": "read", "path": "saf:/note.txt"})[0], SAFE)
        self.assertEqual(self.tool.risk({"action": "write", "path": "saf:/note.txt"})[0], CONFIRM)
        self.assertEqual(self.tool.risk({"action": "delete", "path": "saf:/note.txt"})[0], DANGER)
        self.assertEqual(self.tool.risk({"action": "mkdir", "path": "saf:/Documents"})[0], CONFIRM)
        self.assertEqual(self.tool.risk({"action": "read", "path": "saf:/../secret"})[0], DENIED)
        self.assertEqual(
            self.tool.risk({"action": "read", "path": "saf:/id_ed25519"})[0],
            CONFIRM,
        )

    def test_unconfigured_saf_is_denied(self) -> None:
        saf = FakeSaf()
        saf.configured = False
        tool = FileTool(self.cfg, saf=saf)
        risk, reason = tool.risk({"action": "list", "path": "saf:/"})
        self.assertEqual(risk, DENIED)
        self.assertIn("saf grant", reason)
        self.assertEqual(
            tool.execute({"action": "list", "path": "saf:/"})["error"],
            "aucun dossier SAF autorisé; utilise /saf grant",
        )

    def test_without_saf_interface_saf_path_is_denied(self) -> None:
        tool = FileTool(self.cfg)
        risk, reason = tool.risk({"action": "read", "path": "saf:/note.txt"})
        self.assertEqual(risk, DENIED)
        self.assertIn("SAF", reason)

    def test_local_file_tool_still_works(self) -> None:
        path = Path(self.tmp.name) / "local.txt"
        result = self.tool.execute(
            {"action": "write", "path": str(path), "content": "local"}
        )
        self.assertTrue(result["written"])
        self.assertEqual(
            self.tool.execute({"action": "read", "path": str(path)})["content"],
            "local",
        )


if __name__ == "__main__":
    unittest.main()
