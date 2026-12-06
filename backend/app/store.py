"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 当前写事务：(连接, {模块名: 该事务内的记录快照})
        self.active = ContextVar("workbench_transaction", default=None)
        self.bootstrap()

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def bootstrap(self):
        """建表并补齐种子模块；已存在的模块记录保持不动。"""
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    @contextmanager
    def edit(self, module):
        with self.write_many([module]):
            yield

    @contextmanager
    def write_many(self, modules):
        """跨模块原子写：同一连接同一事务内持有多个模块的快照，提交时一次性落库。"""
        names = list(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            snapshots = {name: self.read(db, name) for name in names}
            token = self.active.set((db, snapshots))
            try:
                yield
            finally:
                self.active.reset(token)
            for name, records in snapshots.items():
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), name),
                )

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        # 下划线开头的是内部台账（回执、交接表），不算业务模块
        return sorted(name for name in SEED_ROWS if not name.startswith("_"))

    def rows(self, module):
        active = self.active.get()
        if active:
            db, snapshots = active
            if module in snapshots:
                return snapshots[module]
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def reset_to_seed(self):
        """把全部模块恢复成种子数据，供测试用例之间隔离。"""
        import copy

        with self.write_many(list(SEED_ROWS)):
            _db, snapshots = self.active.get()
            for name, records in snapshots.items():
                records.clear()
                records.extend(copy.deepcopy(SEED_ROWS[name]))

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key.startswith("_"):
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
