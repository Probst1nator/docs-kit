"""What a cli-tools-kit installer depends on: the --advertise probe, and a repo
named after its tool (so a fresh clone is found and listed under one name)."""
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "main.py"
testing = pytest.importorskip("cli_tools_kit.testing")


def test_advertise_keeps_the_kit_protocol() -> None:
    testing.assert_advertises(str(SCRIPT))


@pytest.mark.skipif(not hasattr(testing, "assert_repo_named_after_tool"),
                    reason="needs cli-tools-kit 1.10")
def test_the_repo_is_named_after_the_tool() -> None:
    testing.assert_repo_named_after_tool(str(SCRIPT))
