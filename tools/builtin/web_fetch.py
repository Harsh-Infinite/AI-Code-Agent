from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.net import UnsafeURLError, assert_public_url

MAX_REDIRECTS = 5
MAX_BODY_CHARS = 100 * 1024


class WebFetchParams(BaseModel):
    url: str = Field(..., description="URL to fetch (must be http:// or https://)")
    timeout: int = Field(
        30,
        ge=5,
        le=120,
        description="Request timeout in seconds (default: 30)",
    )


class WebFetchTool(Tool):
    name = "web_fetch"
    description = "Fetch content from a URL. Returns the response body as text"
    kind = ToolKind.NETWORK
    schema = WebFetchParams
    retryable = True

    async def _check(self, url: str) -> None:
        if not self.config.web_fetch_allow_private:
            await assert_public_url(url)

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = WebFetchParams(**invocation.params)
        url = params.url

        try:
            await self._check(url)
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(params.timeout),
                follow_redirects=False,  # each hop is re-checked below
            ) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    response = await client.get(url)
                    if not response.is_redirect:
                        break
                    url = urljoin(url, response.headers.get("location", ""))
                    await self._check(url)
                else:
                    return ToolResult.error_result(
                        f"Too many redirects (>{MAX_REDIRECTS})"
                    )

                response.raise_for_status()
                text = response.text
        except UnsafeURLError as e:
            return ToolResult.error_result(f"Blocked URL: {e}")
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            message = f"HTTP {status}: {e.response.reason_phrase}"
            if status == 429 or status >= 500:
                return ToolResult.transient_error(message)
            return ToolResult.error_result(message)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            return ToolResult.transient_error(f"Request failed: {e}")
        except Exception as e:
            return ToolResult.error_result(f"Request failed: {e}")

        truncated = len(text) > MAX_BODY_CHARS
        if truncated:
            text = text[:MAX_BODY_CHARS] + "\n... [content truncated]"

        return ToolResult.success_result(
            text,
            truncated=truncated,
            metadata={
                "status_code": response.status_code,
                "final_url": str(response.url),
                "content_length": len(response.content),
            },
        )
