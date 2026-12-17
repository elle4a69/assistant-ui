import asyncio
import copy
import json
import logging
import os
import socket
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

from bson import ObjectId

logger = logging.getLogger("resilient_db")


class InsertOneResult:
    def __init__(self, inserted_id: Any):
        self.inserted_id = inserted_id


class UpdateResult:
    def __init__(self, matched_count: int, modified_count: int):
        self.matched_count = matched_count
        self.modified_count = modified_count


class DeleteResult:
    def __init__(self, deleted_count: int):
        self.deleted_count = deleted_count


def serialize_doc(doc: dict) -> str:
    def default(o):
        if isinstance(o, ObjectId):
            return {"__oid__": str(o)}
        if isinstance(o, datetime):
            return o.isoformat()
        return str(o)
    return json.dumps(doc, default=default)


def deserialize_doc(s: str) -> dict:
    def object_hook(dct):
        if "__oid__" in dct and len(dct) == 1:
            try:
                return ObjectId(dct["__oid__"])
            except Exception:
                return dct["__oid__"]
        return dct
    doc = json.loads(s, object_hook=object_hook)
    if "_id" in doc and not isinstance(doc["_id"], ObjectId) and ObjectId.is_valid(str(doc["_id"])):
        doc["_id"] = ObjectId(str(doc["_id"]))
    return doc


def match_filter(doc: dict, q: Optional[dict]) -> bool:
    if not q:
        return True
    for k, val in q.items():
        if k == "_id":
            doc_id = doc.get("_id")
            if isinstance(val, dict):
                if "$in" in val:
                    str_in = [str(x) for x in val["$in"]]
                    if str(doc_id) not in str_in:
                        return False
                if "$ne" in val:
                    if str(doc_id) == str(val["$ne"]):
                        return False
            else:
                if str(doc_id) != str(val):
                    return False
            continue

        doc_val = doc.get(k)
        if isinstance(val, dict):
            for op, op_val in val.items():
                if op == "$ne":
                    if op_val is None:
                        if doc_val is None:
                            return False
                    else:
                        if doc_val == op_val or str(doc_val) == str(op_val):
                            return False
                elif op == "$in":
                    if not isinstance(op_val, (list, tuple, set)):
                        return False
                    if doc_val not in op_val and str(doc_val) not in [str(x) for x in op_val]:
                        return False
                elif op == "$nin":
                    if not isinstance(op_val, (list, tuple, set)):
                        return True
                    if doc_val in op_val or str(doc_val) in [str(x) for x in op_val]:
                        return False
                elif op == "$exists":
                    if bool(k in doc) != bool(op_val):
                        return False
                else:
                    if doc_val != op_val:
                        return False
        else:
            if isinstance(val, ObjectId) or isinstance(doc_val, ObjectId):
                if str(doc_val) != str(val):
                    return False
            elif doc_val != val:
                return False
    return True


def apply_projection(doc: dict, projection: Optional[dict]) -> dict:
    if not projection:
        return copy.deepcopy(doc)
    doc_copy = copy.deepcopy(doc)
    is_inclusion = any(v for k, v in projection.items() if k != "_id" and v == 1)
    if is_inclusion:
        out = {}
        if projection.get("_id", 1):
            out["_id"] = doc_copy.get("_id")
        for k, v in projection.items():
            if v == 1 and k in doc_copy:
                out[k] = doc_copy[k]
        return out
    else:
        for k, v in projection.items():
            if v == 0:
                doc_copy.pop(k, None)
        return doc_copy


def apply_update_ops(doc: dict, update: dict):
    if "$set" in update:
        for k, v in update["$set"].items():
            doc[k] = copy.deepcopy(v)
    if "$inc" in update:
        for k, v in update["$inc"].items():
            doc[k] = doc.get(k, 0) + v
    if "$push" in update:
        for k, v in update["$push"].items():
            if k not in doc or not isinstance(doc[k], list):
                doc[k] = []
            doc[k].append(copy.deepcopy(v))
    if "$unset" in update:
        for k in update["$unset"]:
            doc.pop(k, None)
    if not any(k.startswith("$") for k in update.keys()):
        for k, v in update.items():
            doc[k] = copy.deepcopy(v)


class LocalCursor:
    def __init__(self, collection, filter_q: Optional[dict] = None, projection: Optional[dict] = None):
        self.collection = collection
        self.filter_q = filter_q or {}
        self.projection = projection
        self.sort_key: Optional[str] = None
        self.sort_dir: int = 1
        self._items: Optional[List[dict]] = None
        self._idx: int = 0

    def sort(self, key_or_list, direction: int = 1):
        if isinstance(key_or_list, list) and key_or_list:
            self.sort_key, self.sort_dir = key_or_list[0]
        else:
            self.sort_key = key_or_list
            self.sort_dir = direction
        return self

    async def _fetch(self) -> List[dict]:
        if self._items is None:
            self._items = await self.collection._execute_find(
                self.filter_q, self.projection, self.sort_key, self.sort_dir
            )
        return self._items

    async def to_list(self, length: Optional[int] = None) -> List[dict]:
        items = await self._fetch()
        if length is not None:
            return items[:length]
        return list(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self._fetch()
        if self._idx < len(self._items):
            item = self._items[self._idx]
            self._idx += 1
            return item
        raise StopAsyncIteration


class LocalCollection:
    def __init__(self, db_engine, name: str):
        self.engine = db_engine
        self.name = name

    async def insert_one(self, doc: dict) -> InsertOneResult:
        return await self.engine.insert_one(self.name, doc)

    def find(self, filter_q: Optional[dict] = None, projection: Optional[dict] = None) -> LocalCursor:
        return LocalCursor(self, filter_q, projection)

    async def _execute_find(self, filter_q: Optional[dict], projection: Optional[dict],
                            sort_key: Optional[str], sort_dir: int) -> List[dict]:
        return await self.engine.find(self.name, filter_q, projection, sort_key, sort_dir)

    async def find_one(self, filter_q: Optional[dict] = None, projection: Optional[dict] = None) -> Optional[dict]:
        return await self.engine.find_one(self.name, filter_q, projection)

    async def update_one(self, filter_q: dict, update: dict) -> UpdateResult:
        return await self.engine.update_one(self.name, filter_q, update)

    async def find_one_and_update(self, filter_q: dict, update: dict, return_document: bool = True,
                                  projection: Optional[dict] = None) -> Optional[dict]:
        return await self.engine.find_one_and_update(self.name, filter_q, update, return_document, projection)

    async def delete_one(self, filter_q: dict) -> DeleteResult:
        return await self.engine.delete_one(self.name, filter_q)

    async def delete_many(self, filter_q: dict) -> DeleteResult:
        return await self.engine.delete_many(self.name, filter_q)

    async def count_documents(self, filter_q: dict) -> int:
        return await self.engine.count_documents(self.name, filter_q)


class LocalSQLiteEngine:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = asyncio.Lock()
        self._memory: Dict[str, Dict[str, dict]] = {}
        self._init_sqlite()

    def _get_conn(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_sqlite(self):
        conn = self._get_conn()
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS mongo_documents (
                    collection TEXT,
                    id TEXT,
                    data TEXT,
                    created_at REAL,
                    PRIMARY KEY (collection, id)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_mongo_documents_coll ON mongo_documents(collection)")
            conn.commit()

            cursor = conn.cursor()
            cursor.execute("SELECT collection, id, data FROM mongo_documents")
            for coll, doc_id, data_str in cursor.fetchall():
                try:
                    doc = deserialize_doc(data_str)
                    if coll not in self._memory:
                        self._memory[coll] = {}
                    self._memory[coll][str(doc["_id"])] = doc
                except Exception as e:
                    logger.warning("Failed to deserialize doc %s in %s: %s", doc_id, coll, e)
        finally:
            conn.close()

    def _persist_doc(self, coll: str, doc: dict):
        id_str = str(doc["_id"])
        data_str = serialize_doc(doc)
        conn = self._get_conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO mongo_documents (collection, id, data, created_at) VALUES (?, ?, ?, ?)",
                (coll, id_str, data_str, time.time())
            )
            conn.commit()
        finally:
            conn.close()

    def _remove_doc(self, coll: str, id_str: str):
        conn = self._get_conn()
        try:
            conn.execute("DELETE FROM mongo_documents WHERE collection = ? AND id = ?", (coll, id_str))
            conn.commit()
        finally:
            conn.close()

    async def insert_one(self, coll: str, doc: dict) -> InsertOneResult:
        async with self._lock:
            if "_id" not in doc:
                doc["_id"] = ObjectId()
            elif isinstance(doc["_id"], str) and ObjectId.is_valid(doc["_id"]):
                doc["_id"] = ObjectId(doc["_id"])
            id_str = str(doc["_id"])
            if coll not in self._memory:
                self._memory[coll] = {}
            self._memory[coll][id_str] = copy.deepcopy(doc)
            self._persist_doc(coll, doc)
            return InsertOneResult(inserted_id=doc["_id"])

    async def find(self, coll: str, filter_q: Optional[dict], projection: Optional[dict],
                   sort_key: Optional[str], sort_dir: int) -> List[dict]:
        async with self._lock:
            docs = list(self._memory.get(coll, {}).values())
            matched = [copy.deepcopy(d) for d in docs if match_filter(d, filter_q)]
            if sort_key:
                def get_sort_val(d):
                    v = d.get(sort_key)
                    if v is None:
                        return (0, "")
                    return (1, str(v) if isinstance(v, (ObjectId, datetime)) else v)
                matched.sort(key=get_sort_val, reverse=(sort_dir == -1 or sort_dir == "desc"))
            return [apply_projection(d, projection) for d in matched]

    async def find_one(self, coll: str, filter_q: Optional[dict] = None,
                       projection: Optional[dict] = None) -> Optional[dict]:
        async with self._lock:
            docs = self._memory.get(coll, {}).values()
            for d in docs:
                if match_filter(d, filter_q):
                    return apply_projection(d, projection)
            return None

    async def update_one(self, coll: str, filter_q: dict, update: dict) -> UpdateResult:
        async with self._lock:
            docs = self._memory.get(coll, {})
            for id_str, d in docs.items():
                if match_filter(d, filter_q):
                    apply_update_ops(d, update)
                    self._persist_doc(coll, d)
                    return UpdateResult(matched_count=1, modified_count=1)
            return UpdateResult(matched_count=0, modified_count=0)

    async def find_one_and_update(self, coll: str, filter_q: dict, update: dict,
                                  return_document: bool = True,
                                  projection: Optional[dict] = None) -> Optional[dict]:
        async with self._lock:
            docs = self._memory.get(coll, {})
            for id_str, d in docs.items():
                if match_filter(d, filter_q):
                    before = copy.deepcopy(d)
                    apply_update_ops(d, update)
                    self._persist_doc(coll, d)
                    target = d if return_document else before
                    return apply_projection(target, projection)
            return None

    async def delete_one(self, coll: str, filter_q: dict) -> DeleteResult:
        async with self._lock:
            docs = self._memory.get(coll, {})
            target_id = None
            for id_str, d in docs.items():
                if match_filter(d, filter_q):
                    target_id = id_str
                    break
            if target_id is not None:
                docs.pop(target_id, None)
                self._remove_doc(coll, target_id)
                return DeleteResult(deleted_count=1)
            return DeleteResult(deleted_count=0)

    async def delete_many(self, coll: str, filter_q: dict) -> DeleteResult:
        async with self._lock:
            docs = self._memory.get(coll, {})
            to_delete = []
            for id_str, d in docs.items():
                if match_filter(d, filter_q):
                    to_delete.append(id_str)
            for tid in to_delete:
                docs.pop(tid, None)
                self._remove_doc(coll, tid)
            return DeleteResult(deleted_count=len(to_delete))

    async def count_documents(self, coll: str, filter_q: dict) -> int:
        async with self._lock:
            docs = self._memory.get(coll, {}).values()
            return sum(1 for d in docs if match_filter(d, filter_q))


class ResilientCollection:
    def __init__(self, db: "ResilientDatabase", name: str):
        self._db = db
        self.name = name
        self._local_coll = LocalCollection(self._db._local_engine, name)

    def _get_motor_coll(self):
        if self._db._is_mongo_online and self._db._motor_db is not None:
            return self._db._motor_db[self.name]
        return None

    async def insert_one(self, doc: dict) -> InsertOneResult:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                res = await motor_coll.insert_one(doc)
                # Keep local mirror synced
                try:
                    await self._local_coll.insert_one(doc)
                except Exception:
                    pass
                return InsertOneResult(inserted_id=res.inserted_id)
            except Exception as e:
                logger.warning("MongoDB error during insert_one on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.insert_one(doc)

    def find(self, filter_q: Optional[dict] = None, projection: Optional[dict] = None):
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                return motor_coll.find(filter_q or {}, projection)
            except Exception as e:
                logger.warning("MongoDB error during find on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return self._local_coll.find(filter_q, projection)

    async def find_one(self, filter_q: Optional[dict] = None, projection: Optional[dict] = None) -> Optional[dict]:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                return await motor_coll.find_one(filter_q, projection)
            except Exception as e:
                logger.warning("MongoDB error during find_one on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.find_one(filter_q, projection)

    async def update_one(self, filter_q: dict, update: dict) -> UpdateResult:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                res = await motor_coll.update_one(filter_q, update)
                try:
                    await self._local_coll.update_one(filter_q, update)
                except Exception:
                    pass
                return UpdateResult(matched_count=res.matched_count, modified_count=res.modified_count)
            except Exception as e:
                logger.warning("MongoDB error during update_one on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.update_one(filter_q, update)

    async def find_one_and_update(self, filter_q: dict, update: dict, return_document: bool = True,
                                  projection: Optional[dict] = None) -> Optional[dict]:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                return await motor_coll.find_one_and_update(filter_q, update, return_document=return_document,
                                                            projection=projection)
            except Exception as e:
                logger.warning("MongoDB error during find_one_and_update on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.find_one_and_update(filter_q, update, return_document, projection)

    async def delete_one(self, filter_q: dict) -> DeleteResult:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                res = await motor_coll.delete_one(filter_q)
                try:
                    await self._local_coll.delete_one(filter_q)
                except Exception:
                    pass
                return DeleteResult(deleted_count=res.deleted_count)
            except Exception as e:
                logger.warning("MongoDB error during delete_one on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.delete_one(filter_q)

    async def delete_many(self, filter_q: dict) -> DeleteResult:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                res = await motor_coll.delete_many(filter_q)
                try:
                    await self._local_coll.delete_many(filter_q)
                except Exception:
                    pass
                return DeleteResult(deleted_count=res.deleted_count)
            except Exception as e:
                logger.warning("MongoDB error during delete_many on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.delete_many(filter_q)

    async def count_documents(self, filter_q: dict) -> int:
        motor_coll = self._get_motor_coll()
        if motor_coll is not None:
            try:
                return await motor_coll.count_documents(filter_q)
            except Exception as e:
                logger.warning("MongoDB error during count_documents on %s: %s. Using local fallback.", self.name, e)
                self._db._is_mongo_online = False
        return await self._local_coll.count_documents(filter_q)


class FakeMotorClient:
    def __init__(self, db: "ResilientDatabase"):
        self._db = db

    def __getitem__(self, name: str):
        return self._db

    def close(self):
        if self._db._motor_client is not None:
            try:
                self._db._motor_client.close()
            except Exception:
                pass


class ResilientDatabase:
    def __init__(self, mongo_url: str, db_name: str, sqlite_path: str):
        self.mongo_url = mongo_url
        self.db_name = db_name
        self.sqlite_path = sqlite_path
        self._local_engine = LocalSQLiteEngine(sqlite_path)
        self._collections: Dict[str, ResilientCollection] = {}
        self._motor_client = None
        self._motor_db = None
        self._is_mongo_online = False
        self._init_connection()

    def _init_connection(self):
        # Quick non-blocking probe to avoid connection hangs
        try:
            parsed = urlparse(self.mongo_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or 27017
            with socket.create_connection((host, port), timeout=0.15):
                from motor.motor_asyncio import AsyncIOMotorClient
                self._motor_client = AsyncIOMotorClient(self.mongo_url, serverSelectionTimeoutMS=1000)
                self._motor_db = self._motor_client[self.db_name]
                self._is_mongo_online = True
                logger.info("Connected to MongoDB at %s", self.mongo_url)
                return
        except Exception:
            self._is_mongo_online = False
            logger.info("MongoDB not available at %s. Local SQLite persistence active (%s).",
                        self.mongo_url, self.sqlite_path)

    @property
    def client(self):
        if self._motor_client is not None and self._is_mongo_online:
            return self._motor_client
        return FakeMotorClient(self)

    def __getitem__(self, name: str) -> ResilientCollection:
        if name not in self._collections:
            self._collections[name] = ResilientCollection(self, name)
        return self._collections[name]

    def __getattr__(self, name: str) -> ResilientCollection:
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name]


_global_resilient_db = None


def get_resilient_db(mongo_url: str, db_name: str, sqlite_path: str) -> ResilientDatabase:
    global _global_resilient_db
    if _global_resilient_db is None:
        _global_resilient_db = ResilientDatabase(mongo_url, db_name, sqlite_path)
    return _global_resilient_db
