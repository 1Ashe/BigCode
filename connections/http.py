"""Outbound HTTP with httpx for fetching and urllib for small hook requests."""
from __future__ import annotations

import asyncio
from urllib.request import Request, urlopen

import httpx

from bigcode.coding.ports import HttpResponse


class _Client:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def get(self, url: str, *, headers: dict[str, str]) -> HttpResponse:
        response = await self._client.get(url, headers=headers)
        return HttpResponse(
            status_code=response.status_code,
            headers=dict(response.headers),
            text=response.text,
            url=str(response.url),
        )

    async def __aenter__(self) -> "_Client":
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self._client.__aexit__(*exc_info)


class HttpxOperations:
    def client(self, timeout: float) -> _Client:
        return _Client(httpx.AsyncClient(follow_redirects=False, timeout=timeout))

    async def request(
        self, method: str, url: str, *, headers, body: str | None = None, timeout: float
    ) -> tuple[int, str]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._request, method, url, dict(headers), body, timeout)

    @staticmethod
    def _request(method: str, url: str, headers: dict[str, str], body: str | None, timeout: float) -> tuple[int, str]:
        data = body.encode() if body else None
        request = Request(url, data=data, headers=headers, method=method)
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode(errors="replace")[:500]
