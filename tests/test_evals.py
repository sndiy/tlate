"""Ensure the evaluation suite has >= 33 cases and passes end-to-end."""

import importlib.util
import sys

import pytest
from helpers import ROOT

SPEC = importlib.util.spec_from_file_location("run_evals", ROOT / "evals" / "run_evals.py")
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


def test_eval_suite_has_at_least_33_cases_and_passes():
    pytest.importorskip("pymupdf", reason="PDF and OCR eval cases require optional [pdf] extra")
    results = MOD.run_all()
    assert len(results) >= 33
    failed = [r for r in results if not r.passed]
    assert failed == [], failed
