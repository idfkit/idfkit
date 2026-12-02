"""Guard the CloudFront redirect function that retires py.idfkit.com and js.idfkit.com (FR-031).

The function is generated from ``redirects/path-map.json`` by ``scripts/build_redirect_function.py``.
These tests check that the committed stack is fresh, that the function fits CloudFront's size
limit, and, where Node is installed, that it sends every captured address, and a set of addresses
nobody published, where ``check_redirects.py`` says it should, as a 301.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS = _REPO_ROOT / "scripts"
_OLD_SITEMAPS = _REPO_ROOT / "old-sitemaps"
_REAL_MAP = _REPO_ROOT / "redirects" / "path-map.json"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


builder = _load("build_redirect_function", _SCRIPTS / "build_redirect_function.py")
gate = _load("check_redirects", _SCRIPTS / "check_redirects.py")

# Addresses no retired host published, to exercise the prefix and fallback steps.
_UNPUBLISHED = (
    "/api/never-existed/",
    "/agent-references/never-existed",
    "/no-such-section/page.html",
    "/getting-started/index.html",
    "/reference",
    "/",
)

# Runs the generated function on each case and prints one Location per line.
_RUNNER = """
const fs = require('fs');
eval(fs.readFileSync(process.argv[1], 'utf8') + '\\nglobalThis.handler = handler;');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const [host, uri, querystring] of cases) {
  const out = handler({request: {uri, querystring, headers: {host: {value: host}}}});
  if (out.statusCode !== 301) throw new Error(`${host}${uri} answered ${out.statusCode}`);
  console.log(out.headers.location.value);
}
"""


def _path_map() -> dict[str, Any]:
    return json.loads(_REAL_MAP.read_text(encoding="utf-8"))


def _expected(host_name: str, path: str) -> str:
    redirect_map = gate.read_map(_REAL_MAP)
    host = redirect_map.host(host_name)
    return gate.rule_for(host, gate.normalize_path(path)).target


def _run(tmp_path: Path, cases: list[tuple[str, str, dict[str, Any]]]) -> list[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    function = tmp_path / "function.js"
    function.write_text(builder.function_code(_path_map()), encoding="utf-8")
    result = subprocess.run(  # noqa: S603
        [node, "-e", _RUNNER, str(function)],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def test_the_committed_stack_is_fresh() -> None:
    assert builder.main(["--check"]) == 0, "rerun scripts/build_redirect_function.py"


def test_the_function_fits_cloudfront() -> None:
    assert len(builder.function_code(_path_map()).encode("utf-8")) <= builder.MAX_FUNCTION_BYTES


def test_every_address_lands_where_the_gate_says(tmp_path: Path) -> None:
    site = _path_map()["unified_site"].rstrip("/")
    cases: list[tuple[str, str, dict[str, Any]]] = []
    expected: list[str] = []
    for host in ("py.idfkit.com", "js.idfkit.com"):
        for address in gate.read_sitemap(_OLD_SITEMAPS / f"{host}{gate.SITEMAP_SUFFIX}"):
            path = address.split(host, 1)[1]
            cases.append((host, path, {}))
            expected.append(site + _expected(host, path))
        for path in _UNPUBLISHED:
            cases.append((host, path, {}))
            expected.append(site + _expected(host, path))

    assert _run(tmp_path, cases) == expected


def test_the_query_string_is_carried_across(tmp_path: Path) -> None:
    query = {
        "q": {"value": "zone"},
        "flag": {"value": ""},
        "t": {"value": "a", "multiValue": [{"value": "a"}, {"value": "b"}]},
    }
    [location] = _run(tmp_path, [("py.idfkit.com", "/idfkit-dev-guide/", query)])
    assert location == "https://developers.idfkit.com/explanation/developing-with-an-ai-assistant/?q=zone&flag&t=a&t=b"


def test_an_unknown_host_keeps_its_path(tmp_path: Path) -> None:
    [location] = _run(tmp_path, [("elsewhere.example", "/some/page/", {})])
    assert location == "https://developers.idfkit.com/some/page/"
