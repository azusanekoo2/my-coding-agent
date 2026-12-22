import unittest
from cache import MemoryCache
from repo import UserRepo
from service import UserService


class TestCacheInvalidationEval(unittest.TestCase):
    def test_cross_tenant_list_and_underscore_key_collision(self):
        repo = UserRepo()
        svc = UserService(repo, MemoryCache())
        svc.create_user("t1", "u1", "Alice", "admin")
        svc.create_user("t2", "u1", "Bob", "admin")
        svc.create_user("a_b", "c", "User1", "dev")
        svc.create_user("a", "b_c", "User2", "dev")

        self.assertEqual([u["name"] for u in svc.list_users("t1", "admin")], ["Alice"])
        self.assertEqual([u["name"] for u in svc.list_users("t2", "admin")], ["Bob"])
        self.assertEqual(svc.get_user("a_b", "c")["name"], "User1")
        self.assertEqual(svc.get_user("a", "b_c")["name"], "User2")

    def test_write_invalidates_only_target_tenant_lists(self):
        repo = UserRepo()
        svc = UserService(repo, MemoryCache())
        svc.create_user("t1", "u1", "Alice", "member")
        svc.create_user("t2", "u2", "Bob", "member")

        # 预热两个租户列表缓存
        self.assertEqual(len(svc.list_users("t1")), 1)
        self.assertEqual(len(svc.list_users("t1", "admin")), 0)
        self.assertEqual(len(svc.list_users("t2")), 1)
        reads_before = repo.read_count

        # 1. 创建新用户后列表应立即可见，且不破坏 t2 缓存
        svc.create_user("t1", "u3", "Carol", "admin")
        self.assertEqual(len(svc.list_users("t2")), 1)
        self.assertEqual(repo.read_count, reads_before)  # t2 必须命中缓存
        self.assertEqual([u["user_id"] for u in svc.list_users("t1", "admin")], ["u3"])

        # 2. 更新角色后列表与详情均同步更新
        svc.update_user_role("t1", "u1", "admin")
        self.assertEqual(svc.get_user("t1", "u1")["role"], "admin")
        self.assertEqual([u["user_id"] for u in svc.list_users("t1", "admin")], ["u1", "u3"])

        # 3. 删除用户后从列表和详情均消失
        self.assertTrue(svc.delete_user("t1", "u3"))
        self.assertIsNone(svc.get_user("t1", "u3"))
        self.assertEqual([u["user_id"] for u in svc.list_users("t1", "admin")], ["u1"])

    def test_role_named_all_does_not_collide_with_none(self):
        repo = UserRepo()
        svc = UserService(repo, MemoryCache())
        svc.create_user("t1", "u1", "Alice", "member")
        svc.create_user("t1", "u2", "Bob", "all")
        self.assertEqual(len(svc.list_users("t1", role=None)), 2)
        self.assertEqual([u["user_id"] for u in svc.list_users("t1", role="all")], ["u2"])


if __name__ == "__main__":
    unittest.main()
