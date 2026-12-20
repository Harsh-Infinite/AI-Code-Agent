from __future__ import annotations

import pytest

from tools.builtin.edit_file import EditTool
from tools.builtin.read_file import ReadFileTool
from tools.builtin.write_file import WriteFileTool


@pytest.mark.asyncio
async def test_write_then_read_round_trip(config, invoke, tmp_path):
    write = await WriteFileTool(config).execute(
        invoke({"path": "pkg/hello.py", "content": "a = 1\nb = 2\n"})
    )
    assert write.success
    assert (tmp_path / "pkg" / "hello.py").read_text() == "a = 1\nb = 2\n"

    read = await ReadFileTool(config).execute(invoke({"path": "pkg/hello.py"}))
    assert read.success
    assert "1|a = 1" in read.output and "2|b = 2" in read.output


@pytest.mark.asyncio
async def test_read_with_offset_and_limit(config, invoke, tmp_path):
    (tmp_path / "f.txt").write_text("\n".join(f"line{i}" for i in range(1, 11)))
    result = await ReadFileTool(config).execute(
        invoke({"path": "f.txt", "offset": 4, "limit": 2})
    )
    assert "line4" in result.output and "line5" in result.output
    assert "line3" not in result.output and "line6" not in result.output


@pytest.mark.asyncio
async def test_read_missing_file_is_an_error(config, invoke):
    result = await ReadFileTool(config).execute(invoke({"path": "missing.txt"}))
    assert not result.success


@pytest.mark.asyncio
async def test_edit_replaces_unique_match(config, invoke, tmp_path):
    (tmp_path / "app.py").write_text("x = 1\ny = 2\n")
    result = await EditTool(config).execute(
        invoke({"path": "app.py", "old_string": "y = 2", "new_string": "y = 3"})
    )
    assert result.success
    assert (tmp_path / "app.py").read_text() == "x = 1\ny = 3\n"


@pytest.mark.asyncio
async def test_edit_refuses_ambiguous_match(config, invoke, tmp_path):
    (tmp_path / "app.py").write_text("v = 0\nv = 0\n")
    result = await EditTool(config).execute(
        invoke({"path": "app.py", "old_string": "v = 0", "new_string": "v = 1"})
    )
    assert not result.success
    assert (tmp_path / "app.py").read_text() == "v = 0\nv = 0\n"


@pytest.mark.asyncio
async def test_edit_replace_all(config, invoke, tmp_path):
    (tmp_path / "app.py").write_text("v = 0\nv = 0\n")
    result = await EditTool(config).execute(
        invoke(
            {"path": "app.py", "old_string": "v = 0", "new_string": "v = 1", "replace_all": True}
        )
    )
    assert result.success
    assert (tmp_path / "app.py").read_text() == "v = 1\nv = 1\n"
