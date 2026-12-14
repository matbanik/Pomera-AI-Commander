"""Check MCP startup and lazy tool imports in fresh Python processes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.mcp


def run_child(*args):
    env = os.environ.copy()
    env.pop("OPENBLAS_NUM_THREADS", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def test_gui_entry_point_lists_mcp_tools():
    result = run_child("pomera.py", "--mcp-server", "--list-tools")

    assert result.returncode == 0, result.stderr
    assert "pomera_smart_diff" in result.stdout


def test_gui_entry_point_hands_off_before_gui_imports():
    result = run_child("-c", textwrap.dedent('''
        import json
        import runpy
        import sys

        sys.argv = ["pomera.py", "--mcp-server", "--list-tools"]
        try:
            runpy.run_path("pomera.py", run_name="__main__")
        except SystemExit:
            pass
        print(json.dumps([
            name for name in ("reportlab", "docx", "pyaudio")
            if name in sys.modules
        ]))
    '''))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []


def test_smart_diff_keeps_mcp_imports_lightweight():
    result = run_child("-c", textwrap.dedent('''
        import json
        import os
        import sys

        import pomera_mcp_server
        from core.mcp.tool_registry import ToolRegistry

        registry = ToolRegistry()
        result = registry.execute("pomera_smart_diff", {
            "action": "compare_2way",
            "before": '{"a":1}',
            "after": '{"a":2}',
            "format": "json",
        })
        print(json.dumps({
            "result_text": "\\n".join(
                item["text"] for item in result.to_dict()["content"]
                if item.get("type") == "text"
            ),
            # tkinter is left out: core/__init__.py imports it (~2 MB), which is
            # small next to the GUI stack and OpenBLAS this test guards against.
            "gui_modules": [
                name for name in ("reportlab", "docx", "pyaudio")
                if name in sys.modules
            ],
            "pandas_is_none": sys.modules.get("pandas") is None,
            "polars_is_none": sys.modules.get("polars") is None,
            "openblas_num_threads": os.environ["OPENBLAS_NUM_THREADS"],
        }))
    '''))

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert '"success": true' in report["result_text"]
    assert report["gui_modules"] == []
    assert report["pandas_is_none"] is True
    assert report["polars_is_none"] is True
    assert report["openblas_num_threads"] == "1"
