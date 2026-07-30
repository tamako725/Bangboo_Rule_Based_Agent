import unittest

from line_c_dev import classify_explicit_intent


class ExplicitNegativeIntentTests(unittest.TestCase):
    def test_directed_negative_phrases_are_not_misclassified_upstream(self):
        expected = {
            "讨厌你": "teasing", "讨厌邦布": "teasing", "你臭臭的": "teasing",
            "你不可爱": "teasing", "你一点都不可爱": "teasing",
            "你去一边": "command", "不和你玩": "goodbye",
            "你看看别的邦布多乖呀": "teasing",
        }
        for text, intent in expected.items():
            with self.subTest(text=text):
                self.assertEqual(classify_explicit_intent(text), intent)

    def test_unrelated_dislike_is_left_to_semantic_classifier(self):
        self.assertIsNone(classify_explicit_intent("讨厌"))
        self.assertIsNone(classify_explicit_intent("我讨厌冰激凌"))


if __name__ == "__main__":
    unittest.main()
