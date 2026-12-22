import unittest
from config_parser import parse_config


class TestParserBasic(unittest.TestCase):
    def test_simple_kv(self):
        cfg = parse_config("host = 127.0.0.1\nport = 8000 # 端口\n")
        self.assertEqual(cfg, {"host": "127.0.0.1", "port": "8000"})


if __name__ == "__main__":
    unittest.main()
