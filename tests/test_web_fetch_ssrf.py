from __future__ import annotations

import pytest

from tools.builtin.web_fetch import WebFetchTool
from utils import net
from utils.net import UnsafeURLError, assert_public_url, is_public_ip


@pytest.mark.parametrize(
    "ip,public",
    [
        ("8.8.8.8", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("192.168.0.10", False),
        ("172.16.5.5", False),
        ("169.254.169.254", False),  # cloud metadata
        ("::1", False),
        ("::ffff:10.0.0.1", False),  # IPv4-mapped private
        ("0.0.0.0", False),
    ],
)
def test_is_public_ip(ip, public):
    assert is_public_ip(ip) is public


@pytest.mark.asyncio
async def test_rejects_non_http_schemes():
    with pytest.raises(UnsafeURLError):
        await assert_public_url("file:///etc/passwd")


@pytest.mark.asyncio
async def test_rejects_hostname_resolving_to_private(monkeypatch):
    async def fake_resolve(host):
        return ["10.0.0.7"]  # e.g. a DNS name pointed at an internal service

    monkeypatch.setattr(net, "resolve_host", fake_resolve)
    with pytest.raises(UnsafeURLError):
        await assert_public_url("https://innocent-looking.example/")


@pytest.mark.asyncio
async def test_allows_public_host(monkeypatch):
    async def fake_resolve(host):
        return ["93.184.215.14"]

    monkeypatch.setattr(net, "resolve_host", fake_resolve)
    await assert_public_url("https://example.com/")


@pytest.mark.asyncio
async def test_web_fetch_blocks_metadata_endpoint(config, invoke):
    tool = WebFetchTool(config)
    result = await tool.execute(invoke({"url": "http://169.254.169.254/latest/meta-data/"}))
    assert not result.success
    assert result.error.startswith("Blocked URL")
    assert not result.is_transient  # a blocked URL must not be retried


@pytest.mark.asyncio
async def test_web_fetch_blocks_localhost(config, invoke):
    result = await WebFetchTool(config).execute(invoke({"url": "http://localhost:8080/admin"}))
    assert not result.success and "Blocked URL" in result.error
