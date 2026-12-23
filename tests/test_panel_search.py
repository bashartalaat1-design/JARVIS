"""The panel's Search button must filter like chat does.

He typed "write abou cell" in the Web Intelligence panel and got six chess sites.
The panel route was calling the raw search and printing everything, so the filter
that already existed for chat never ran on it.
"""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.intelligence import search_query
from jarvis.intelligence.web_research import WebSearchService

CHESS = [
    {"title": "Chess.com - Play Chess Online", "url": "https://www.chess.com/", "snippet": "Play chess for free"},
    {"title": "ICC Chess Club", "url": "https://www.chessclub.com/", "snippet": "chess videos and lessons"},
    {"title": "Chess lessons for beginners", "url": "https://chess.example/lessons", "snippet": "learn chess"},
]
CELLS = [
    {"title": "Cell (biology) - Wikipedia", "url": "https://en.wikipedia.org/wiki/Cell_(biology)",
     "snippet": "The cell is the basic structural unit of all organisms"},
    {"title": "What is a cell?", "url": "https://example.org/cell", "snippet": "cell membrane and nucleus"},
]


_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-panel-"))
atexit.register(shutil.rmtree, _ROOT, True)


class _AnyCall:
    def __call__(self, *args, **kwargs):
        return 0

    def __getattr__(self, name):
        return _AnyCall()


def setUpModule():
    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia = types.ModuleType("pywinauto.uia_defines")
    uia.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia)
    if "jarvis.main" in sys.modules:
        return
    for key, folder in (("DATA_DIR", "data"), ("WORKSPACE_DIR", "workspace"), ("LOGS_DIR", "logs")):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    import jarvis.main  # noqa: F401 - imported here, after the Windows stubs


def main_module():
    import importlib

    return importlib.import_module("jarvis.main")


class TermTests(unittest.TestCase):
    def test_the_typo_and_the_filler_leave_one_real_term(self):
        plan = search_query.build("write abou cell")

        self.assertIn("cell", plan.terms)
        self.assertNotIn("write", [term.lower() for term in plan.terms])

    def test_no_usable_term_drops_everything_instead_of_accepting_it(self):
        self.assertEqual(search_query.rank(CHESS, ("",)), [])

    def test_the_chess_results_share_nothing_and_are_dropped(self):
        plan = search_query.build("write abou cell")

        kept = search_query.rank(CHESS + CELLS, plan.terms, english_terms=plan.english_terms)

        self.assertEqual([row["url"] for row in kept][0], "https://en.wikipedia.org/wiki/Cell_(biology)")
        self.assertTrue(all("chess" not in str(row["url"]) for row in kept))


class PanelPathTests(unittest.TestCase):
    def service(self, batch):
        service = WebSearchService()
        service.search = lambda query, limit=8: list(batch)
        service.videos_enabled = False
        return service

    def test_the_panel_search_returns_only_what_matches(self):
        service = self.service(CHESS + CELLS)

        module = main_module()
        with patch.object(module, "web_research", service):
            response = module.web_search(module.WebSearchRequest(query="write abou cell", limit=6))

        urls = [row["url"] for row in response["results"]]
        self.assertTrue(urls)
        self.assertTrue(all("chess" not in url for url in urls))
        self.assertTrue(response["relevant"])

    def test_a_screenful_of_unrelated_cards_becomes_one_sentence(self):
        service = self.service(CHESS)

        module = main_module()
        with patch.object(module, "web_research", service):
            response = module.web_search(module.WebSearchRequest(query="write abou cell", limit=6))

        self.assertEqual(response["results"], [])
        self.assertFalse(response["relevant"])
        self.assertIn("مالقيتش", response["message"])


if __name__ == "__main__":
    unittest.main()
