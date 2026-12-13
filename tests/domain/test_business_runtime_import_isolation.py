from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_BUSINESS_IMPORT_FIREWALL = (
    "import importlib,importlib.abc,sys\n"
    "F=('argus.domain.ingestion',)\n"
    "class G(importlib.abc.MetaPathFinder):\n"
    " def find_spec(self,n,p=None,t=None):\n"
    "  if any(n==r or n.startswith(r+'.') for r in F): raise ImportError('firewall:'+n)\n"
    "sys.meta_path.insert(0,G());importlib.import_module(sys.argv[1])\n"
    "for root in F:\n"
    " assert not any(m==root or m.startswith(root+'.') for m in sys.modules),root"
)

_BUSINESS_IMPORT_FIREWALL_MODULES = ("argus.domain.business.fact_blockers",)


@pytest.mark.parametrize("module", _BUSINESS_IMPORT_FIREWALL_MODULES)
def test_business_modules_pass_import_firewall(module: str) -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _BUSINESS_IMPORT_FIREWALL, module],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
