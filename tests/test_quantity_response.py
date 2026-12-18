from fractions import Fraction
from unittest import TestCase

from ryze.content_checks import parse_quantity_response


class QuantityResponseTests(TestCase):
    def test_accepts_plain_and_named_answers_to_the_container_question(self):
        questions = {
            "en": "A container holds 12 cups when full. If it is 3/4 full, how many cups does it contain?",
            "es": "Un recipiente lleno contiene 12 tazas. Si está lleno a 3/4, ¿cuántas tazas contiene?",
        }
        for locale, answers in (("en", ("9", "9 cups", "Nine cups.")),
                                ("es", ("9", "9 tazas", "Nueve tazas."))):
            for answer in answers:
                with self.subTest(locale=locale, answer=answer):
                    self.assertEqual(parse_quantity_response(answer, questions[locale], locale), Fraction(9))

    def test_accepts_known_units_and_returns_the_value_in_the_asked_unit(self):
        for answer, question, locale, value in (
            ("12 counters", "How many counters are blue?", "en", Fraction(12)),
            ("0,5 metros", "¿Cuál es la longitud en metros?", "es", Fraction(1, 2)),
            ("50cm", "What is the length in centimeters?", "en", Fraction(50)),
            ("1 cup", "How many cups are left?", "en", Fraction(1)),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(parse_quantity_response(answer, question, locale), value)

    def test_rejects_wrong_units_and_competing_or_ambiguous_responses(self):
        for answer, question, locale in (
            ("9 counters", "How many cups are left?", "en"),
            ("9 cups and 3 cups", "How many cups are left?", "en"),
            ("9 cups maybe", "How many cups are left?", "en"),
            ("9 cups", "There are 12 cups. What is 12 × 3/4?", "en"),
            ("9 cups", "How many cups and how many counters are left?", "en"),
            ("9 cups", "How many scoops can you make from 12 cups?", "en"),
            ("9 tazas", "¿Cuántas fichas son azules?", "es"),
            ("9 m", "How many m/s was the speed?", "en"),
            ("9 meters", "How many meters per second was the speed?", "en"),
            ("500 mm", "What is the length in centimeters?", "en"),
            ("1/0 cups", "How many cups are left?", "en"),
        ):
            with self.subTest(answer=answer, question=question):
                self.assertIsNone(parse_quantity_response(answer, question, locale))
