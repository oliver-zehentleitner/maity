"""One fake of the forge's opener for every test of a forge request (`forge.request`): the
probe's reads, the App's calls and the OAuth code exchange."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from maity_hub import forge


class WithHeaders:
    """A successful answer that carries headers: the JSON body and the headers as sent."""

    def __init__(self, body: Any, headers: dict[str, str]) -> None:
        self.body = body
        self.headers = headers


class FakeOpener:
    """Answers by URL, records each request it was given.

    `answers` is keyed by the full URL or, on the API host, by the path; each with its query
    or without it. An answer is the JSON body, None for a 404, an int for that status, a
    `(status, headers)` pair, a `WithHeaders` success, or an exception to raise. `raw` holds a
    file's bytes for a request in the raw media type."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.raw: dict[str, bytes] = {}
        self.requests: list[urllib.request.Request] = []

    def _answer(self, url: str) -> Any:
        path = (
            url.removeprefix(f"https://{forge.API_HOST}")
            if url.startswith(f"https://{forge.API_HOST}/")
            else None
        )
        for key in (url, url.split("?")[0], path, path.split("?")[0] if path else None):
            if key is not None and key in self.answers:
                return self.answers[key]
        return None

    def open(self, request: urllib.request.Request, timeout: float) -> Any:
        self.requests.append(request)
        path = request.full_url.removeprefix(f"https://{forge.API_HOST}")
        if request.get_header("Accept") == forge.GITHUB_RAW and path in self.raw:
            return io.BytesIO(self.raw[path])
        answer = self._answer(request.full_url)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, WithHeaders):
            said = email.message.Message()
            for name, value in answer.headers.items():
                said[name] = value
            body = io.BytesIO(json.dumps(answer.body).encode())
            body.headers = said  # type: ignore[attr-defined]
            return body
        if isinstance(answer, tuple):  # (status, headers)
            status, headers = answer
            raise urllib.error.HTTPError(request.full_url, status, "error", headers, None)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "error", {}, None)  # type: ignore[arg-type]
        if answer is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)  # type: ignore[arg-type]
        return io.BytesIO(json.dumps(answer).encode())


def install(monkeypatch: pytest.MonkeyPatch) -> FakeOpener:
    """A `FakeOpener` in place of the forge's opener, for this test."""
    fake = FakeOpener()
    monkeypatch.setattr(forge, "_opener", fake)
    return fake
