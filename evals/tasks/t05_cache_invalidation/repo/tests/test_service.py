import unittest
from cache import MemoryCache
from repo import UserRepo
from service import UserService


class TestServiceBasic(unittest.TestCase):
    def test_single_tenant_get_uses_cache(self):
        repo = UserRepo()
        svc = UserService(repo, MemoryCache())
        svc.create_user("t1", "u1", "Alice", "admin")
        self.assertEqual(svc.get_user("t1", "u1")["name"], "Alice")
        reads = repo.read_count
        self.assertEqual(svc.get_user("t1", "u1")["name"], "Alice")
        self.assertEqual(repo.read_count, reads)


if __name__ == "__main__":
    unittest.main()
