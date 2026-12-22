import unittest
from config_parser import parse_config


class TestParserEval(unittest.TestCase):
    def test_hash_inside_quotes_and_trailing_comment(self):
        text = 'color = "#ff00aa" # primary\nurl = "https://a.com/#sec"\n'
        self.assertEqual(
            parse_config(text),
            {"color": "#ff00aa", "url": "https://a.com/#sec"},
        )

    def test_escapes_inside_quotes(self):
        text = 'quote = "say \\"hi\\""\npath = "C:\\\\data\\\\a"\nmulti = "a\\nb"\n'
        res = parse_config(text)
        self.assertEqual(res["quote"], 'say "hi"')
        self.assertEqual(res["path"], "C:\\data\\a")
        self.assertEqual(res["multi"], "a\nb")

    def test_line_continuation(self):
        text = "items = alpha,\\\n    beta,\\\n    gamma # end\n"
        self.assertEqual(parse_config(text), {"items": "alpha,beta,gamma"})

    def test_unclosed_quote_raises(self):
        with self.assertRaises(ValueError):
            parse_config('title = "unclosed\n')


if __name__ == "__main__":
    unittest.main()
