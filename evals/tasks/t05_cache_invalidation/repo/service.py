"""带缓存的多租户用户目录服务。"""

from cache import MemoryCache
from repo import UserRepo


class UserService:
    def __init__(self, repo: UserRepo, cache: MemoryCache) -> None:
        self.repo = repo
        self.cache = cache

    def _user_key(self, tenant_id: str, user_id: str) -> str:
        return f"user_{tenant_id}_{user_id}"

    def _list_key(self, tenant_id: str, role: str | None) -> str:
        # Bug: 漏了 tenant_id，且简单拼接容易冲突
        return f"list_{role or 'all'}"

    def create_user(self, tenant_id: str, user_id: str, name: str, role: str) -> dict:
        return self.repo.upsert(tenant_id, user_id, name, role)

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
        return updated

    def delete_user(self, tenant_id: str, user_id: str) -> bool:
        ok = self.repo.delete(tenant_id, user_id)
        if ok:
            self.cache.delete(self._user_key(tenant_id, user_id))
        return ok
