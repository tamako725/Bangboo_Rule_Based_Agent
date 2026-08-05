import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "diary"))
from keyword_normalizer import normalize_keywords


class KeywordNormalizerTests(unittest.TestCase):
    def test_bangboo_variants(self):
        for source in ("邦布", "你好帮布", "帮不你在吗", "棒布过来一下"):
            normalized, keyword = normalize_keywords(source)
            self.assertEqual(keyword, "邦布", source)
            self.assertIn("邦布", normalized, source)

    def test_ees_variants(self):
        for source in (
            "伊埃斯", "你好伊艾斯", "一爱斯你在吗", "E S",
            "ES你听得到吗", "我刚才在叫ES", "你好，E.S！",
        ):
            normalized, keyword = normalize_keywords(source)
            self.assertEqual(keyword, "伊埃斯", source)
            self.assertIn("伊埃斯", normalized, source)

    def test_negative_phrases(self):
        for source in (
            "你到底帮不帮", "我需要帮助", "这块帆布", "我也是",
            "什么意思", "YES", "TEST", "ESM模块",
        ):
            normalized, keyword = normalize_keywords(source)
            self.assertEqual(keyword, "none", source)
            self.assertEqual(normalized, source, source)


if __name__ == "__main__":
    unittest.main()
