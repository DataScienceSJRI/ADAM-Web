"""A small in-memory stand-in for the Supabase client.

It filters and writes real rows, so a test can assert what ended up in a table
and not only which calls were made.
"""
from postgrest.exceptions import APIError


class _Result:
    def __init__(self, data, count=None):
        self.data = data
        self.count = len(data) if count is None and isinstance(data, list) else count


class _Query:
    def __init__(self, db, table):
        self.db, self.table_name = db, table
        self.filters, self.action, self.payload = [], "select", None
        self.single_mode, self.window, self.negate = None, None, False

    # -- filters
    def _where(self, test):
        negate, self.negate = self.negate, False
        self.filters.append((lambda row: not test(row)) if negate else test)
        return self

    def eq(self, column, value):
        return self._where(lambda r: r.get(column) == value)

    def neq(self, column, value):
        return self._where(lambda r: r.get(column) != value)

    def in_(self, column, values):
        return self._where(lambda r: r.get(column) in list(values))

    def is_(self, column, value):
        return self._where(lambda r: r.get(column) is None)

    def gte(self, column, value):
        return self._where(lambda r: r.get(column) is not None and r[column] >= value)

    def lte(self, column, value):
        return self._where(lambda r: r.get(column) is not None and r[column] <= value)

    def gt(self, column, value):
        return self._where(lambda r: r.get(column) is not None and r[column] > value)

    def lt(self, column, value):
        return self._where(lambda r: r.get(column) is not None and r[column] < value)

    def like(self, column, pattern):
        return self._where(lambda r: str(r.get(column, "")).startswith(pattern.rstrip("%")))

    def ilike(self, column, pattern):
        return self._where(lambda r: pattern.strip("%").lower() in str(r.get(column, "")).lower())

    def or_(self, *_):
        return self

    @property
    def not_(self):
        self.negate = True
        return self

    # -- shape
    def select(self, *_, **__):
        return self

    def order(self, *_, **__):
        return self

    def range(self, start, end):
        self.window = (start, end + 1)
        return self

    def limit(self, n):
        self.window = (0, n)
        return self

    def single(self):
        self.single_mode = "single"
        return self

    def maybe_single(self):
        self.single_mode = "maybe"
        return self

    # -- writes
    def insert(self, payload, **_):
        self.action, self.payload = "insert", payload
        return self

    upsert = insert

    def update(self, payload, **_):
        self.action, self.payload = "update", payload
        return self

    def delete(self):
        self.action = "delete"
        return self

    def _check_columns(self, row):
        allowed = self.db.columns.get(self.table_name)
        unknown = set(row) - allowed if allowed else set()
        if unknown:
            raise APIError({"code": "PGRST204", "message": f"no column {sorted(unknown)}"})

    def execute(self):
        if self.table_name in self.db.broken:
            raise APIError({"code": "57014", "message": f"{self.table_name} is unavailable"})
        rows = self.db.tables.setdefault(self.table_name, [])
        if self.action == "insert":
            new = self.payload if isinstance(self.payload, list) else [self.payload]
            for row in new:
                self._check_columns(row)
            rows.extend(dict(r) for r in new)
            return _Result([dict(r) for r in new])
        found = [r for r in rows if all(test(r) for test in self.filters)]
        if self.action == "update":
            self._check_columns(self.payload)
            for row in found:
                row.update(self.payload)
        elif self.action == "delete":
            self.db.tables[self.table_name] = [r for r in rows if r not in found]
        total = len(found)
        if self.window:
            found = found[self.window[0]:self.window[1]]
        data = [dict(r) for r in found]
        # The real client returns None, not an empty result, when maybe_single finds nothing.
        if self.single_mode == "maybe":
            return _Result(data[0], 1) if data else None
        if self.single_mode == "single":
            if len(data) != 1:
                raise APIError({"code": "PGRST116", "message": "expected one row"})
            return _Result(data[0], 1)
        return _Result(data, total)


class FakeDB:
    def __init__(self, tables=None, columns=None, broken=()):
        self.tables = {name: [dict(r) for r in rows] for name, rows in (tables or {}).items()}
        self.columns = columns or {}
        self.broken = set(broken)

    def table(self, name):
        return _Query(self, name)

    from_ = table

    def rpc(self, name, *_, **__):
        return _Query(self, f"rpc:{name}")
