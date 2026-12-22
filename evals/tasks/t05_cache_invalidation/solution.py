from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "service.py").write_text(
        '''"""带缓存的多租户用户目录服务（无冲突键 + 租户级精确失效）。"""

import json
from cache import MemoryCache
from repo import UserRepo


class UserService:
    def __init__(self, repo: UserRepo, cache: MemoryCache) -> None:
        self.repo = repo
        self.cache = cache

    def _tenant_prefix(self, tenant_id: str) -> str:
        return f"t:{json.dumps(tenant_id, ensure_ascii=False)}:"

    def _user_key(self, tenant_id: str, user_id: str) -> str:
        return f"{self._tenant_prefix(tenant_id)}user:{json.dumps(user_id, ensure_ascii=False)}"

    def _list_prefix(self, tenant_id: str) -> str:
        return f"{self._tenant_prefix(tenant_id)}list:"

    def _list_key(self, tenant_id: str, role: str | None) -> str:
        return f"{self._list_prefix(tenant_id)}{json.dumps(role, ensure_ascii=False)}"

    def _invalidate_tenant_lists(self, tenant_id: str) -> None:
        self.cache.delete_prefix(self._list_prefix(tenant_id))

    def create_user(self, tenant_id: str, user_id: str, name: str, role: str) -> dict:
        rec = self.repo.upsert(tenant_id, user_id, name, role)
        self.cache.delete(self._user_key(tenant_id, user_id))
        self._invalidate_tenant_lists(tenant_id)
        return rec

    def get_user(self, tenant_id: str, user_id: str) -> dict | None:
        key = self._user_key(tenant_id, user_id)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        user = self.repo.get(tenant_id, user_id)
        if user is not None:
            self.cache.set(key, user)
        return user

    def list_users(self, tenant_id: str, role: str | None = None) -> list[dict]:
        key = self._list_key(tenant_id, role)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        rows = self.repo.list_by_tenant(tenant_id, role=role)
        self.cache.set(key, rows)
        return rows

    def update_user_role(self, tenant_id: str, user_id: str, new_role: str) -> dict | None:
        user = self.repo.get(tenant_id, user_id)
        if user is None:
            return None
        updated = self.repo.upsert(tenant_id, user_id, user["name"], new_role)
        self.cache.delete(self._user_key(tenant_id, user_id))
        self._invalidate_tenant_lists(tenant_id)
        return updated

    def delete_user(self, tenant_id: str, user_id: str) -> bool:
        ok = self.repo.delete(tenant_id, user_id)
        if ok:
            self.cache.delete(self._user_key(tenant_id, user_id))
            self._invalidate_tenant_lists(tenant_id)
        return ok
''',
        encoding="utf-8",
    )
