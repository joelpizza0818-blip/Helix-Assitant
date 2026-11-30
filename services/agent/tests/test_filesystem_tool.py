import pytest

from services.agent.tools.filesystem_tool import FilesystemTool


@pytest.mark.asyncio
async def test_list_alias_lists_directory(tmp_path):
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")

    result = await FilesystemTool().execute({"operation": "list", "path": str(tmp_path)})

    assert result.success is True
    assert result.output == [{"name": "hello.txt", "is_dir": False}]


@pytest.mark.asyncio
async def test_filesystem_operation_aliases_are_documented():
    operations = FilesystemTool().get_schema()["properties"]["operation"]["enum"]

    assert "list" in operations
    assert "list_directory" in operations


@pytest.mark.asyncio
async def test_check_exists_alias_reports_file_presence(tmp_path):
    target = tmp_path / "present.txt"
    target.write_text("ok", encoding="utf-8")

    result = await FilesystemTool().execute({"operation": "check_exists", "path": str(target)})

    assert result.success is True
    assert result.output is True


@pytest.mark.asyncio
async def test_create_alias_creates_directory_or_file(tmp_path):
    directory = tmp_path / "new-folder"
    file_path = tmp_path / "new.txt"

    directory_result = await FilesystemTool().execute({"operation": "create", "path": str(directory)})
    file_result = await FilesystemTool().execute({"operation": "create", "path": str(file_path), "content": "hello"})

    assert directory_result.success is True and directory.is_dir()
    assert file_result.success is True and file_path.read_text(encoding="utf-8") == "hello"


@pytest.mark.asyncio
async def test_read_binary_file_returns_safe_metadata_instead_of_utf8_failure(tmp_path):
    target = tmp_path / "image.bin"
    target.write_bytes(b"\x00\xff\x10")

    result = await FilesystemTool().execute({"operation": "read_file", "path": str(target)})

    assert result.success is True
    assert result.output["binary"] is True
    assert result.output["size_bytes"] == 3
