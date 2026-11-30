from pathlib import Path

import pytest

from hooks.hook_system import HookSystem
from tools.base import ToolInvocation
from tools.builtin.edit_file import EditTool
from tools.builtin.glob import GlobTool
from tools.builtin.grep import GrepTool
from tools.builtin.list_dir import ListDirTool
from tools.builtin.read_file import ReadFileTool
from tools.builtin.shell import ShellTool
from tools.builtin.write_file import WriteFileTool
from tools.registry import create_default_registry


def inv(workdir, **params):
    return ToolInvocation(params=params, cwd=workdir)


async def test_write_then_read_with_offset_and_limit(config, workdir):
    await WriteFileTool(config).execute(inv(workdir, path="a/b.txt", content="l1\nl2\nl3\nl4\n"))
    res = await ReadFileTool(config).execute(inv(workdir, path="a/b.txt", offset=2, limit=2))
    assert res.success
    assert "l2" in res.output and "l3" in res.output
    assert "l1" not in res.output and "l4" not in res.output


async def test_read_missing_file_fails_cleanly(config, workdir):
    res = await ReadFileTool(config).execute(inv(workdir, path="nope.txt"))
    assert not res.success and res.error


async def test_edit_replaces_unique_text_and_returns_diff(config, workdir):
    f = workdir / "m.py"
    f.write_text("x = 1\ny = 2\n")
    res = await EditTool(config).execute(inv(workdir, path="m.py", old_string="y = 2", new_string="y = 3"))
    assert res.success
    assert f.read_text() == "x = 1\ny = 3\n"
    assert res.diff is not None and "+y = 3" in res.diff.to_diff()


async def test_edit_refuses_ambiguous_match_unless_replace_all(config, workdir):
    f = workdir / "m.py"
    f.write_text("a\na\n")
    res = await EditTool(config).execute(inv(workdir, path="m.py", old_string="a", new_string="b"))
    assert not res.success and f.read_text() == "a\na\n"
    res = await EditTool(config).execute(
        inv(workdir, path="m.py", old_string="a", new_string="b", replace_all=True)
    )
    assert res.success and f.read_text() == "b\nb\n"


async def test_list_dir_grep_glob(config, workdir):
    (workdir / "src").mkdir()
    (workdir / "src" / "app.py").write_text("def handler():\n    return 42\n")
    (workdir / "notes.md").write_text("nothing here\n")
    (workdir / ".hidden").write_text("secret\n")

    listing = await ListDirTool(config).execute(inv(workdir, path="."))
    assert "src" in listing.output and "notes.md" in listing.output
    assert ".hidden" not in listing.output

    grep = await GrepTool(config).execute(inv(workdir, pattern=r"def \w+\(", path="."))
    assert grep.success and "app.py" in grep.output

    glob = await GlobTool(config).execute(inv(workdir, pattern="**/*.py"))
    assert glob.success and "app.py" in glob.output and "notes.md" not in glob.output


async def test_shell_runs_command_in_cwd(config, workdir):
    res = await ShellTool(config).execute(inv(workdir, command="pwd && echo hello"))
    assert res.success
    assert "hello" in res.output and Path(workdir).name in res.output


async def test_shell_strips_secret_env_vars(config, workdir, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "leak-me")
    res = await ShellTool(config).execute(inv(workdir, command="env"))
    assert "leak-me" not in res.output


@pytest.mark.parametrize("cmd", ["rm -rf /", "rm  -rf  /", "RM -RF /", "shutdown now"])
async def test_shell_blocks_destructive_commands(config, workdir, cmd):
    tool = ShellTool(config)
    confirmation = await tool.get_confirmation(inv(workdir, command=cmd))
    assert confirmation.is_dangerous
    res = await tool.execute(inv(workdir, command=cmd))
    assert not res.success and res.metadata.get("blocked")


def test_every_builtin_schema_is_valid_openai_function(config):
    schemas = create_default_registry(config).get_schemas()
    names = [s["name"] for s in schemas]
    assert len(names) == len(set(names))
    assert {"read_file", "write_file", "edit", "shell", "grep", "glob"} <= set(names)
    for s in schemas:
        assert s["parameters"]["type"] == "object"
        assert isinstance(s["parameters"]["properties"], dict)


def test_allowed_tools_filters_registry(config):
    config.allowed_tools = ["read_file", "grep"]
    names = {t.name for t in create_default_registry(config).get_tools()}
    assert names == {"read_file", "grep"}


async def test_registry_turns_tool_exception_into_error_result(config, workdir):
    registry = create_default_registry(config)

    async def boom(invocation):
        raise RuntimeError("disk on fire")

    registry.get("list_dir").execute = boom
    res = await registry.invoke("list_dir", {"path": "."}, workdir, HookSystem(config))
    assert not res.success
    assert "disk on fire" in res.error
    assert res.metadata == {"tool_name": "list_dir"}
