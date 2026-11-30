"""Small, non-interactive web search for simple factual requests."""

from __future__ import annotations

import asyncio
import html
import re
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen
from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class BackgroundSearchTool(BaseTool):
    @property
    def name(self) -> str:
        return "background_search"

    @property
    def description(self) -> str:
        return ("Run a lightweight web search in the background and return a few "
                "direct results without opening or controlling a browser. Use for "
                "simple factual questions where one source is enough; use browser_control "
                "for extensive, multi-source research or page interaction.")

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        query = params.get("query") if isinstance(params, dict) else None
        return isinstance(query, str) and 1 <= len(query.strip()) <= 300

    def get_schema(self) -> Dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": {
            "type": "object", "properties": {
                "query": {"type": "string", "maxLength": 300},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 8, "default": 5},
            }, "required": ["query"]}}

    @staticmethod
    def _fetch(query: str, limit: int) -> list[dict[str, str]]:
        request = Request(
            "https://html.duckduckgo.com/html/?q=" + quote(query),
            headers={"User-Agent": "HELIX background search/1.0"},
        )
        with urlopen(request, timeout=8) as response:
            body = response.read().decode("utf-8", errors="replace")
        results = []
        for match in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.I | re.S):
            url = unquote(html.unescape(match.group(1)))
            title = re.sub(r"<[^>]+>", "", html.unescape(match.group(2))).strip()
            if url.startswith("//"):
                url = "https:" + url
            if title and url:
                results.append({"title": title, "url": url})
            if len(results) >= limit:
                break
        return results

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(False, None, "query must contain between 1 and 300 characters.")
        limit = max(1, min(int(params.get("max_results", 5)), 8))
        try:
            results = await asyncio.to_thread(self._fetch, params["query"].strip(), limit)
        except Exception as error:
            return ToolResult(False, None, f"Background search failed: {error}", safe_to_retry=True, allow_replan=True)
        return ToolResult(True, {"query": params["query"].strip(), "results": results})
