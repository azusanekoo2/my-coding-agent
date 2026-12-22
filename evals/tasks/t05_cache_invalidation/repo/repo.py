"""模拟底层用户数据库（带查询计数方便验证缓存命中）。"""


class UserRepo:
    def __init__(self) -> None:
        self._users: dict[tuple[str, str], dict] = {}
        self.read_count = 0

    def upsert(self, tenant_id: str, user_id: str, name: str, role: str) -> dict:
        rec = {"tenant_id": tenant_id, "user_id": user_id, "name": name, "role": role}
        self._users[(tenant_id, user_id)] = rec
        return dict(rec)

    def get(self, tenant_id: str, user_id: str) -> dict | None:
        self.read_count += 1
        rec = self._users.get((tenant_id, user_id))
        return dict(rec) if rec else None

    def list_by_tenant(self, tenant_id: str, role: str | None = None) -> list[dict]:
        self.read_count += 1
        rows = [dict(u) for (tid, _), u in self._users.items() if tid == tenant_id]
        if role is not None:
            rows = [u for u in rows if u["role"] == role]
        rows.sort(key=lambda u: u["user_id"])
        return rows

    def delete(self, tenant_id: str, user_id: str) -> bool:
        return self._users.pop((tenant_id, user_id), None) is not None
