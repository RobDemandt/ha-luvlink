"""Static validation checks for HACS and Hassfest compliance."""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMP = ROOT / "custom_components" / "luvlink"


def test_all_python_files_parse_cleanly():
    py_files = list(COMP.rglob("*.py"))
    assert len(py_files) >= 10
    for path in py_files:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_manifest_hassfest_compliance():
    manifest = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:]), "manifest.json keys after domain/name must be sorted"
    assert manifest["domain"] == "luvlink"
    assert manifest["config_flow"] is True
    assert manifest["version"]
    assert manifest["documentation"].startswith("https://")
    assert manifest["issue_tracker"].startswith("https://")
    assert manifest["codeowners"]


def test_hacs_json_valid():
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"] == "LuvLink"


def test_strings_and_translations_match():
    strings = json.loads((COMP / "strings.json").read_text(encoding="utf-8"))
    en = json.loads((COMP / "translations" / "en.json").read_text(encoding="utf-8"))
    assert strings == en
    assert "[%key:" not in json.dumps(en)
