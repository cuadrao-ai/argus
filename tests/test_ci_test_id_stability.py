"""Catch collection identities that change between fresh Python processes."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts/ci/check_test_ids.py"


class TestIdStabilityTests(unittest.TestCase):
    def run_check(
        self, source: str, *, duplicate: bool = False, addopts: str = ""
    ) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            sample = work / "test_sample.py"
            sample.write_text(source, encoding="utf-8")
            if duplicate:
                (work / "conftest.py").write_text(
                    "def pytest_collection_modifyitems(items):\n    items *= 2\n",
                    encoding="utf-8",
                )
            return subprocess.run(
                [sys.executable, str(CHECK), str(sample)],
                cwd=ROOT,
                env={
                    **os.environ,
                    "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                    "PYTEST_ADDOPTS": addopts,
                },
                capture_output=True,
                text=True,
                timeout=30,
            )

    def test_random_automatic_ids_are_rejected(self) -> None:
        result = self.run_check(
            "import pytest\nfrom uuid import uuid4\n"
            "@pytest.mark.parametrize('value', [str(uuid4())])\n"
            "def test_value(value):\n    raise AssertionError('must not execute')\n"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Test IDs differ", result.stderr)
        self.assertIn("test_value[", result.stderr)

    def test_seeded_generated_parameters_require_explicit_ids(self) -> None:
        samples = [
            "from faker import Faker\nfake = Faker()\nFaker.seed(42)\n"
            "@pytest.mark.parametrize('value', [fake.name()])\n",
            "import random as rng\nrng.seed(42)\n"
            "@pytest.mark.parametrize('value', [rng.randint(0, 100)])\n",
            "from random import randint as draw, seed\nseed(42)\n"
            "values = [(draw(0, 100), None)]\n"
            "@pytest.mark.parametrize(argnames='value,other', argvalues=values)\n",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                result = self.run_check(
                    "import pytest\n"
                    + sample
                    + (
                        "def test_value(value, other):\n    pass\n"
                        if "value,other" in sample
                        else "def test_value(value):\n    pass\n"
                    )
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("explicit parameter IDs", result.stderr)

    def test_generated_parameter_lint_handles_ids_aliases_and_containers(self) -> None:
        from scripts.ci.check_test_ids import generated_parameter_lines

        prelude = (
            "import pytest as pt\nfrom faker import Faker as Factory\n"
            "import random as rng\nfake = Factory()\n"
        )
        cases = [
            ("'value', [fake.name()]", True),
            ("'value', [fake.name()], ids=None", True),
            ("'value', [fake.name()], ids=['name']", False),
            ("'value', [fake.name()], False, ['name']", False),
            ("'value', [pt.param(fake.name(), id='name')]", False),
            ("'value', [pt.param(fake.name(), id=None)]", True),
            ("'value', [pt.param(fake.name(), id='name'), fake.name()]", True),
            ("'value', [{'name': fake.name()}]", False),
            ("'value', [(fake.name(),)]", False),
            ("'value,other', [(fake.name(), None)]", True),
            ("['value'], [(fake.name(),)]", True),
            ("'value,', [(fake.name(),)]", False),
            ("['value', 'other'], [({'name': fake.name()}, None)]", False),
            ("'value', [fake.name() for _ in range(2)]", True),
            ("'value', [rng.Random(42).randint(0, 100)]", True),
            ("'value', ['literal']", False),
        ]
        for arguments, rejected in cases:
            with self.subTest(arguments=arguments):
                source = (
                    prelude
                    + f"@pt.mark.parametrize({arguments})\ndef test_value(): pass\n"
                )
                self.assertEqual(bool(generated_parameter_lines(source)), rejected)
        self.assertEqual(
            generated_parameter_lines(
                "import pytest\nclass Stub: pass\nfake = Stub()\n"
                "@pytest.mark.parametrize('value', [fake.name()])\ndef test_value(): pass\n"
            ),
            [],
        )

    def test_literal_ids_cover_each_generated_parameter_row(self) -> None:
        from scripts.ci.check_test_ids import generated_parameter_lines

        prelude = "import pytest\nimport random\nrandom.seed(42)\n"
        cases = [
            ("[random.random()], ids=[None]", True),
            ("[random.random()], ids=[]", True),
            ("[random.random()], ids=()", True),
            ("[random.random(), random.random()], ids=['a']", True),
            ("[random.random(), random.random()], ids=('a', None)", True),
            ("[random.random()], ids=[1]", True),
            ("[random.random() for _ in range(2)], ids=['a', None]", True),
            ("[random.random() for _ in range(2)], ids=['a', 'b']", False),
            ("[random.random(), random.random()], ids=['a', 'b']", False),
            ("[random.random(), random.random()], ids=('a', 'b')", False),
            ("[random.random(), 1], ids=['a', None]", False),
            ("[1, random.random()], ids=[None, 'b']", False),
            ("[pytest.param(random.random(), id='a')], ids=[None]", False),
            ("[pytest.param(random.random(), id='a')], ids=[]", False),
            (
                "[random.random(), pytest.param(random.random(), id='b')], ids=['a']",
                False,
            ),
            ("[pytest.param(random.random(), id=None)], ids=[None]", True),
            ("[random.random()], ids=lambda value: 'a'", False),
            ("[random.random()], ids=case_ids", False),
        ]
        for arguments, rejected in cases:
            with self.subTest(arguments=arguments):
                source = (
                    prelude
                    + f"@pytest.mark.parametrize('value', {arguments})\ndef test_value(value): pass\n"
                )
                self.assertEqual(bool(generated_parameter_lines(source)), rejected)

    def test_seeded_values_with_fallback_ids_are_rejected(self) -> None:
        for ids in ("[None, None]", "[]", "['first']"):
            with self.subTest(ids=ids):
                result = self.run_check(
                    "import pytest\nfrom faker import Faker\n"
                    "fake = Faker()\nFaker.seed(42)\n"
                    f"@pytest.mark.parametrize('value', [fake.name(), fake.name()], ids={ids})\n"
                    "def test_value(value):\n    raise AssertionError('must not execute')\n"
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("explicit parameter IDs", result.stderr)

    def test_random_explicit_ids_are_rejected(self) -> None:
        result = self.run_check(
            "import pytest\nfrom uuid import uuid4\n"
            "@pytest.mark.parametrize('value', [1], ids=lambda value: str(uuid4()))\n"
            "def test_value(value):\n    pass\n"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Test IDs differ", result.stderr)

    def test_time_based_automatic_ids_are_rejected(self) -> None:
        result = self.run_check(
            "import pytest\nfrom time import time_ns\n"
            "@pytest.mark.parametrize('value', [time_ns()])\n"
            "def test_value(value):\n    raise AssertionError('must not execute')\n"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Test IDs differ", result.stderr)

    def test_explicit_ids_allow_random_values_without_executing_tests(self) -> None:
        result = self.run_check(
            "import pytest\nfrom uuid import uuid4\n"
            "@pytest.mark.parametrize('value', [str(uuid4())], ids=['random-value'])\n"
            "def test_value(value):\n    raise AssertionError('must not execute')\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stable test IDs: 1", result.stdout)

    def test_collection_failure_is_rejected(self) -> None:
        result = self.run_check("raise RuntimeError('synthetic collection failure')\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Collection 1 failed", result.stderr)

    def test_empty_collection_is_rejected(self) -> None:
        result = self.run_check("")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Collection 1 failed", result.stderr)

    def test_duplicate_ids_are_rejected(self) -> None:
        result = self.run_check("def test_value():\n    pass\n", duplicate=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("duplicate test IDs", result.stderr)

    def test_inherited_selection_cannot_hide_tests(self) -> None:
        result = self.run_check(
            "def test_value():\n    pass\n", addopts="-k nonexistent_case"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stable test IDs: 1", result.stdout)

    def test_backend_collection_ids_are_stable(self) -> None:
        result = subprocess.run(
            [sys.executable, str(CHECK)],
            cwd=ROOT,
            env={**os.environ, "PYTEST_ADDOPTS": ""},
            capture_output=True,
            text=True,
            timeout=660,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
