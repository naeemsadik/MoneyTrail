"""The only code that calls Byte City.

It adds the key, waits for the rate limit, turns errors into types, and removes phone numbers
from every answer before anyone else sees it.
"""
import asyncio
import logging
from urllib.parse import quote, urlsplit

import httpx

from app.city.limiter import Limiter, Priority
from app.config import Connection
from app.privacy import redact

log = logging.getLogger("city")
PAGE = 50


def _id(value: str) -> str:
    """Ids may come from a message a stranger wrote, so they can never change the path."""
    return quote(value, safe="")


class CityError(Exception):
    """The city answered no. `code` is its fixed error code. The request did not happen."""

    def __init__(self, status: int, code: str, message: str, body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}


class CityUncertain(Exception):
    """No clear answer. An acting request may or may not have worked."""


class CityClient:
    def __init__(self, connection: Connection, transport: httpx.AsyncBaseTransport | None = None):
        self.name = connection.name
        self._base = connection.url
        self._http = httpx.AsyncClient(
            base_url=connection.url,
            headers={"Authorization": f"Bearer {connection.key}"},
            timeout=httpx.Timeout(10.0, connect=4.0),
            transport=transport,
        )
        self._limiters: dict[str, Limiter] = {}

    async def close(self) -> None:
        await self._http.aclose()

    # --- plumbing ---------------------------------------------------------------------------

    async def _send(self, run: str, method: str, path: str, priority: Priority, **kwargs) -> httpx.Response:
        limiter = self._limiters.setdefault(run, Limiter())
        while True:
            await limiter.turn(priority)
            try:
                response = await self._http.request(method, path, **kwargs)
            except httpx.ConnectError as error:
                raise CityError(503, "CITY_UNREACHABLE", type(error).__name__) from error
            except httpx.HTTPError as error:
                raise CityUncertain(f"{method} {path}: {type(error).__name__}") from error
            if response.status_code < 400:
                return response
            body = self._error_body(response)
            code = body.get("error", f"HTTP_{response.status_code}")
            if code == "SLOW_DOWN":
                limiter.pause(1.0)
                continue
            if response.status_code == 504 or (response.status_code >= 500 and "error" not in body):
                raise CityUncertain(f"{method} {path}: {code}")
            raise CityError(response.status_code, code, str(body.get("message", "")), body)

    @staticmethod
    def _error_body(response: httpx.Response) -> dict:
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    async def _read(self, run: str, path: str, priority: Priority = Priority.DECIDE, **params) -> dict:
        """Reading is safe to repeat, so a lost answer is simply asked for again."""
        for attempt in range(3):
            try:
                return redact((await self._send(run, "GET", path, priority, params=params)).json())
            except (CityUncertain, CityError) as error:
                temporary = isinstance(error, CityUncertain) or error.status >= 500
                if attempt == 2 or not temporary:
                    raise
                await asyncio.sleep(0.4 * 2**attempt)
        raise AssertionError("unreachable")

    async def _post(self, run: str, path: str, body: dict, priority: Priority, key: str | None = None) -> dict:
        headers = {"Idempotency-Key": key} if key else {}
        return redact((await self._send(run, "POST", path, priority, json=body, headers=headers)).json())

    def _path_of(self, url: str) -> str:
        """Files come with a url. Only its path is used, so our key can never leave the city."""
        parts = urlsplit(url)
        return parts.path + (f"?{parts.query}" if parts.query else "")

    async def download(self, run: str, url: str) -> bytes:
        for attempt in range(3):
            try:
                return (await self._send(run, "GET", self._path_of(url), Priority.DECIDE)).content
            except CityUncertain:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5)
        raise AssertionError("unreachable")

    async def _pages(self, run: str, path: str) -> list[dict]:
        found: list[dict] = []
        while True:
            page = await self._read(run, path, Priority.REST, limit=PAGE, offset=len(found))
            found += page["documents"]
            if not page["next"] or not page["documents"]:
                return found

    # --- reading ----------------------------------------------------------------------------

    async def library(self) -> list[dict]:
        return await self._pages("", "/v1/documents")

    async def run_documents(self, run: str) -> list[dict]:
        return await self._pages(run, f"/v1/runs/{run}/documents")

    async def run_state(self, run: str) -> dict:
        return await self._read(run, f"/v1/runs/{run}", Priority.REST)

    async def inbox(self, run: str, after: int) -> list[dict]:
        """Raw events: the intake hashes them first and redacts them itself."""
        path = f"/v1/runs/{run}/inbox"
        response = await self._send(run, "GET", path, Priority.REST, params={"after": after})
        return response.json()["events"]

    async def action(self, run: str, action_id: str) -> dict:
        return await self._read(run, f"/v1/runs/{run}/actions/{_id(action_id)}")

    async def freeze(self, run: str, freeze_id: str) -> dict:
        return await self._read(run, f"/v1/runs/{run}/freezes/{_id(freeze_id)}")

    async def transfer(self, run: str, ref: str) -> dict:
        return await self._read(run, f"/v1/runs/{run}/transfers/{_id(ref)}")

    async def account(self, run: str, account_id: str) -> dict:
        return await self._read(run, f"/v1/runs/{run}/accounts/{_id(account_id)}")

    async def account_transfers(self, run: str, account_id: str, back_to: str) -> list[dict]:
        """Newest first. One answer holds at most 200, so go on until it reaches back far enough."""
        found: dict[str, dict] = {}
        until = ""
        while True:
            path = f"/v1/runs/{run}/accounts/{_id(account_id)}/transfers"
            page = (await self._read(run, path, **({"to": until} if until else {})))["transfers"]
            fresh = [t for t in page if t["ref"] not in found]
            found.update({t["ref"]: t for t in fresh})
            if len(page) < 200 or not fresh or page[-1]["at"] < back_to:
                return list(found.values())
            until = page[-1]["at"]

    # --- acting -----------------------------------------------------------------------------

    async def connect(self, run: str, bank: str, token: str) -> None:
        await self._post(run, f"/v1/runs/{run}/banks/{bank}/connect", {"token": token}, Priority.ACT)

    async def reply(self, run: str, message_id: str, text: str) -> None:
        await self._post(run, f"/v1/runs/{run}/messages/{message_id}/reply", {"message": text}, Priority.REST)

    async def open_case(self, run: str, message_ids: list[str]) -> str:
        """Returns the case's id. A message that is already in a case tells us which one."""
        try:
            answer = await self._post(run, f"/v1/runs/{run}/cases", {"message_ids": message_ids}, Priority.ACT)
        except CityError as error:
            if error.code == "MESSAGE_IN_CASE" and error.body.get("case_id"):
                return error.body["case_id"]
            raise
        return answer["case_id"]

    async def add_message(self, run: str, case_id: str, message_id: str) -> str:
        try:
            path = f"/v1/runs/{run}/cases/{case_id}/messages"
            return (await self._post(run, path, {"message_id": message_id}, Priority.ACT))["case_id"]
        except CityError as error:
            if error.code == "MESSAGE_IN_CASE" and error.body.get("case_id"):
                return error.body["case_id"]
            raise

    async def act(self, run: str, case_id: str, body: dict, key: str) -> dict:
        urgent = body["type"] in ("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE", "ESCALATE")
        priority = Priority.ACT if urgent else Priority.REST
        return await self._post(run, f"/v1/runs/{run}/cases/{case_id}/actions", body, priority, key)

    async def close_case(self, run: str, case_id: str, body: dict) -> None:
        await self._post(run, f"/v1/runs/{run}/cases/{case_id}/close", body, Priority.ACT)
