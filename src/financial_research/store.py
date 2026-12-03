from __future__ import annotations

import asyncio
import sqlite3
from typing import Protocol

from azure.core import MatchConditions
from azure.cosmos import exceptions
from azure.cosmos.aio import ContainerProxy, CosmosClient

from .models import Run, now


class Conflict(Exception):
    pass


class Store(Protocol):
    async def get(self, owner: str, run_id: str) -> Run | None: ...
    async def list(self, owner: str) -> list[Run]: ...
    async def save(self, run: Run, *, create: bool = False) -> None: ...
    async def save_payload(
        self, owner: str, run_id: str, activity_id: str, reference: str, text: str
    ) -> None: ...
    async def get_payload(self, owner: str, run_id: str, activity_id: str, reference: str) -> str | None: ...
    async def close(self) -> None: ...


class SQLiteStore:
    """Local demo persistence, with compare-and-swap shared across connections."""

    def __init__(self, path: str):
        self.path = path
        with sqlite3.connect(path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs "
                "(id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS xray_payloads "
                "(owner TEXT NOT NULL, run_id TEXT NOT NULL, activity_id TEXT NOT NULL, "
                "reference TEXT NOT NULL, body TEXT NOT NULL, "
                "PRIMARY KEY (owner, run_id, activity_id, reference))"
            )

    async def get(self, owner: str, run_id: str) -> Run | None:
        def read():
            with sqlite3.connect(self.path) as db:
                row = db.execute("SELECT body FROM runs WHERE id=? AND owner=?", (run_id, owner)).fetchone()
                return Run.model_validate_json(row[0]) if row else None

        return await asyncio.to_thread(read)

    async def list(self, owner: str) -> list[Run]:
        def read():
            with sqlite3.connect(self.path) as db:
                return [
                    Run.model_validate_json(row[0])
                    for row in db.execute(
                        "SELECT body FROM runs WHERE owner=? ORDER BY rowid DESC LIMIT 50",
                        (owner,),
                    )
                ]

        return await asyncio.to_thread(read)

    async def save(self, run: Run, *, create: bool = False) -> None:
        updated = run.model_copy(update={"revision": run.revision + 1, "updated_at": now()})

        def write():
            with sqlite3.connect(self.path) as db:
                if create:
                    try:
                        db.execute(
                            "INSERT INTO runs VALUES (?, ?, ?, ?)",
                            (run.id, run.owner, updated.revision, updated.model_dump_json()),
                        )
                    except sqlite3.IntegrityError as error:
                        raise Conflict("Research run already exists.") from error
                else:
                    cursor = db.execute(
                        "UPDATE runs SET revision=?, body=? WHERE id=? AND owner=? AND revision=?",
                        (updated.revision, updated.model_dump_json(), run.id, run.owner, run.revision),
                    )
                    if cursor.rowcount != 1:
                        raise Conflict("Research run changed. Refresh before continuing.")

        await asyncio.to_thread(write)
        run.revision = updated.revision
        run.updated_at = updated.updated_at

    async def save_payload(
        self, owner: str, run_id: str, activity_id: str, reference: str, text: str
    ) -> None:
        def write():
            with sqlite3.connect(self.path) as db:
                db.execute(
                    "INSERT OR IGNORE INTO xray_payloads VALUES (?, ?, ?, ?, ?)",
                    (owner, run_id, activity_id, reference, text),
                )

        await asyncio.to_thread(write)

    async def get_payload(self, owner: str, run_id: str, activity_id: str, reference: str) -> str | None:
        def read():
            with sqlite3.connect(self.path) as db:
                row = db.execute(
                    "SELECT body FROM xray_payloads "
                    "WHERE owner=? AND run_id=? AND activity_id=? AND reference=?",
                    (owner, run_id, activity_id, reference),
                ).fetchone()
                return row[0] if row else None

        return await asyncio.to_thread(read)

    async def close(self) -> None:
        pass


class CosmosStore:
    def __init__(self, client: CosmosClient, database: str, container: str):
        self.client = client
        self.container: ContainerProxy = client.get_database_client(database).get_container_client(container)

    async def get(self, owner: str, run_id: str) -> Run | None:
        try:
            body = await self.container.read_item(run_id, partition_key=owner)
        except exceptions.CosmosResourceNotFoundError:
            return None
        if body.get("record_type") == "xray_payload":
            return None
        return Run.model_validate({k: v for k, v in body.items() if not k.startswith("_")})

    async def list(self, owner: str) -> list[Run]:
        items = self.container.query_items(
            query="SELECT TOP 50 * FROM c WHERE c.owner=@owner AND IS_DEFINED(c.plan) "
            "ORDER BY c.created_at DESC",
            parameters=[{"name": "@owner", "value": owner}],
            partition_key=owner,
        )
        return [
            Run.model_validate({k: v for k, v in item.items() if not k.startswith("_")})
            async for item in items
        ]

    async def save(self, run: Run, *, create: bool = False) -> None:
        updated = run.model_copy(update={"revision": run.revision + 1, "updated_at": now()})
        try:
            if create:
                await self.container.create_item(updated.model_dump())
            else:
                current = await self.container.read_item(run.id, partition_key=run.owner)
                if current["revision"] != run.revision:
                    raise Conflict("Research run changed. Refresh before continuing.")
                await self.container.replace_item(
                    run.id,
                    updated.model_dump(),
                    etag=current["_etag"],
                    match_condition=MatchConditions.IfNotModified,
                )
        except (exceptions.CosmosResourceExistsError, exceptions.CosmosAccessConditionFailedError) as error:
            raise Conflict("Research run changed. Refresh before continuing.") from error
        run.revision = updated.revision
        run.updated_at = updated.updated_at

    async def save_payload(
        self, owner: str, run_id: str, activity_id: str, reference: str, text: str
    ) -> None:
        parts = [text[index : index + 64_000] for index in range(0, len(text), 64_000)] or [""]
        for index, part in enumerate(parts):
            await self.container.upsert_item(
                {
                    "id": f"xray-{run_id}-{activity_id}-{reference}-{index}",
                    "owner": owner,
                    "record_type": "xray_payload",
                    "text": part,
                    "parts": len(parts),
                },
                initial_headers={"x-ms-indexing-directive": "Exclude"},
            )

    async def get_payload(self, owner: str, run_id: str, activity_id: str, reference: str) -> str | None:
        prefix = f"xray-{run_id}-{activity_id}-{reference}-"
        try:
            first = await self.container.read_item(prefix + "0", partition_key=owner)
            parts = [first["text"]]
            for index in range(1, first["parts"]):
                part = await self.container.read_item(prefix + str(index), partition_key=owner)
                parts.append(part["text"])
            return "".join(parts)
        except exceptions.CosmosResourceNotFoundError:
            return None

    async def close(self) -> None:
        await self.client.close()
