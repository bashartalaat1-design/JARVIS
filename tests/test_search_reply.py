"""What he reads when the summariser is down, and when nothing was relevant.

The reply is written by code, not by a model, so it can be tested directly: a
degraded search shows the results that ARE about his question, each with its own
title, address and snippet line, plus the queries that ran - and a search where
nothing was relevant says that instead of printing unrelated links.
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

MAIN = None
_ROOT = Path(tempfile.mkdtemp(prefix="jarvis-search-reply-"))
_ORIGINAL_WINDLL = getattr(ctypes, "windll", None)
atexit.register(shutil.rmtree, _ROOT, True)


class _AnyCall:
    def __call__(self, *args, **kwargs):
        return 0

    def __getattr__(self, name):
        return _AnyCall()


def _stub_windows_modules():
    ctypes.windll = types.SimpleNamespace(user32=_AnyCall(), kernel32=_AnyCall(), shcore=_AnyCall())
    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda *args, **kwargs: None
    pythoncom.CoUninitialize = lambda *args, **kwargs: None
    pywinauto = types.ModuleType("pywinauto")
    pywinauto.Desktop = object
    uia_defines = types.ModuleType("pywinauto.uia_defines")
    uia_defines.IUIA = object
    sys.modules.setdefault("pythoncom", pythoncom)
    sys.modules.setdefault("pywinauto", pywinauto)
    sys.modules.setdefault("pywinauto.uia_defines", uia_defines)


def setUpModule():
    global MAIN
    _stub_windows_modules()
    if "jarvis.main" in sys.modules:
        MAIN = sys.modules["jarvis.main"]
        return
    for key, folder in (("DATA_DIR", "data"), ("WORKSPACE_DIR", "workspace"), ("LOGS_DIR", "logs")):
        os.environ[key] = str(_ROOT / folder)
    from jarvis.core import config

    config.settings.data_dir = _ROOT / "data"
    config.settings.workspace_dir = _ROOT / "workspace"
    config.settings.logs_dir = _ROOT / "logs"
    for folder in (_ROOT / "data", _ROOT / "workspace", _ROOT / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    import jarvis.main as main_module

    MAIN = main_module


def tearDownModule():
    if _ORIGINAL_WINDLL is None:
        try:
            del ctypes.windll
        except AttributeError:
            pass
    else:
        ctypes.windll = _ORIGINAL_WINDLL


DETAIL_RESULTS = [
    {
        "title": "مواد تنتج الكهرباء: المواد البيزوكهربائية",
        "url": "https://example.com/ar/piezoelectric",
        "snippet": "مادة خفيفة تنتج الكهرباء لما تتحط تحت ضغط",
    }
]


class DegradedReplyTests(unittest.TestCase):
    def test_the_list_is_labelled_and_carries_a_snippet_per_result(self):
        reply = MAIN.describe_web_research(
            {
                "status": "ok",
                "detail": {
                    "query": "ماده تنتج الكهرباء",
                    "model_unavailable": True,
                    "model": "llama-3.3-70b-versatile",
                    "results": DETAIL_RESULTS,
                    "query_line": "بحثت بـ: ماده تنتج الكهرباء | material electricity",
                },
            },
            arabic=True,
        )

        self.assertIn("مش قادر ألخص المصادر", reply)
        self.assertIn("llama-3.3-70b-versatile", reply)
        self.assertIn("example.com/ar/piezoelectric", reply)
        self.assertIn("مادة خفيفة تنتج الكهرباء", reply)
        self.assertIn("بحثت بـ", reply)

    def test_a_normal_answer_keeps_the_sources_and_still_names_the_queries(self):
        reply = MAIN.describe_web_research(
            {
                "status": "ok",
                "detail": {
                    "query": "ماده تنتج الكهرباء",
                    "answer": "المواد البيزوكهربائية تنتج الكهرباء [1].",
                    "sources": [{"id": "1", "title": "بيزو", "url": "https://example.com/ar/piezo"}],
                    "query_line": "بحثت بـ: ماده تنتج الكهرباء | material electricity",
                },
            },
            arabic=True,
        )

        self.assertIn("البيزوكهربائية", reply)
        self.assertIn("المصادر", reply)
        self.assertIn("بحثت بـ", reply)

    def test_nothing_relevant_is_said_in_one_sentence_with_an_offer(self):
        reply = MAIN.describe_web_research(
            {
                "status": "failed",
                "reason": "search_unavailable",
                "message": "The search returned nothing relevant to the question. Nothing unrelated was passed on.",
                "detail": {"query": "ماده تنتج الكهرباء"},
            },
            arabic=True,
        )

        self.assertIn("مالقيتش حاجة ليها علاقة", reply)
        self.assertIn("عايز أدور بصيغة تانية", reply)
        self.assertNotIn("365scores", reply)


if __name__ == "__main__":
    unittest.main()
