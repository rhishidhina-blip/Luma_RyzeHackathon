from fractions import Fraction
from unittest import TestCase

from ryze.content_checks import (bilingual_numeric_issues, numeric_claim_issues, parse_numeric_answer)
from ryze.contracts import Bilingual


class ContentChecksTests(TestCase):
    def test_rejects_translation_changing_fraction_and_false_equivalence(self):
        original = Bilingual("One half and two quarters describe the same amount.",
                             "Un tercio y dos cuartos describen la misma cantidad.")
        issues = bilingual_numeric_issues(original)
        self.assertIn("English and Spanish quantities or units differ.", issues)
        self.assertIn("es: The claimed equivalent numeric values differ.", issues)
        self.assertTrue(numeric_claim_issues("2 + 2 = 5 is the result.", "en"))
        self.assertFalse(numeric_claim_issues("Does 2 + 2 = 5?", "en"))

    def test_accepts_correct_equivalence_and_localized_measures(self):
        self.assertEqual(bilingual_numeric_issues(Bilingual(
            "Two quarters equal one half.", "Dos cuartos equivalen a un medio."
        )), ())
        self.assertEqual(bilingual_numeric_issues(Bilingual(
            "The path is 1 km.", "El camino mide 1000 metros."
        )), ())
        self.assertTrue(bilingual_numeric_issues(Bilingual(
            "The path is 1 km.", "El camino mide 1 kg."
        )))

    def test_numeric_answers_must_be_standalone(self):
        self.assertEqual(parse_numeric_answer("Dos cuartos.", "es"), Fraction(1, 2))
        self.assertEqual(parse_numeric_answer("0,5", "es"), Fraction(1, 2))
        self.assertIsNone(parse_numeric_answer("I think two or three.", "en"))

