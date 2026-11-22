import runpy
from pathlib import Path


def test_reference_example_runs(tmp_path):
    module = runpy.run_path("examples/reference_close.py")
    result = module["run"](tmp_path)
    assert result["matches"] == 2
    assert result["exceptions"] == ["B3"]
    assert Path(result["pack"]).exists()
