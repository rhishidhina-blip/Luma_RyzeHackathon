"""Deterministic checks for supported bilingual quantities and numeric claims."""

from collections import Counter
from fractions import Fraction
import operator
import re

from .contracts import Bilingual, Locale


_CARDINAL = {
    "en": dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11))),
    "es": dict(zip("uno dos tres cuatro cinco seis siete ocho nueve diez".split(), range(1, 11))),
}
_DENOMINATOR = {
    "en": {
        "half": 2, "halves": 2, "third": 3, "thirds": 3, "quarter": 4, "quarters": 4,
        "fourth": 4, "fourths": 4, "fifth": 5, "fifths": 5, "sixth": 6, "sixths": 6,
        "seventh": 7, "sevenths": 7, "eighth": 8, "eighths": 8, "ninth": 9,
        "ninths": 9, "tenth": 10, "tenths": 10,
    },
    "es": {
        "medio": 2, "media": 2, "medios": 2, "medias": 2, "mitad": 2, "mitades": 2,
        "tercio": 3, "tercios": 3, "cuarto": 4, "cuartos": 4, "quinto": 5,
        "quintos": 5, "sexto": 6, "sextos": 6, "séptimo": 7, "séptimos": 7,
        "octavo": 8, "octavos": 8, "noveno": 9, "novenos": 9, "décimo": 10, "décimos": 10,
    },
}
_UNITS = {
    "m": ("length", 1000), "meter": ("length", 1000), "meters": ("length", 1000),
    "metro": ("length", 1000), "metros": ("length", 1000),
    "km": ("length", 1000000), "kilometers": ("length", 1000000), "kilómetros": ("length", 1000000),
    "cm": ("length", 10), "centimeters": ("length", 10), "centímetros": ("length", 10),
    "mm": ("length", 1), "millimeters": ("length", 1), "milímetros": ("length", 1),
    "g": ("mass", 1), "grams": ("mass", 1), "gramos": ("mass", 1),
    "kg": ("mass", 1000), "kilograms": ("mass", 1000), "kilogramos": ("mass", 1000),
    "s": ("time", 1), "seconds": ("time", 1), "segundos": ("time", 1),
    "min": ("time", 60), "minutes": ("time", 60), "minutos": ("time", 60),
    "hours": ("time", 3600), "horas": ("time", 3600),
    "%": ("percentage", 1), "percent": ("percentage", 1), "por ciento": ("percentage", 1),
}
_NUMBER = r"[+\-−]?\d{1,8}(?:\s*/\s*\d{1,8}|[.,]\d{1,8})?"
_OPERATOR = {"+": operator.add, "-": operator.sub, "−": operator.sub,
             "*": operator.mul, "×": operator.mul, "÷": operator.truediv}
_EQUIVALENCE = {
    "en": (r"(?:and)\b.*\b(?:are equivalent|describe the same amount)", r"(?:equal(?:s)?|is equivalent to)"),
    "es": (r"(?:y)\b.*\b(?:son equivalentes|describen la misma cantidad)", r"(?:equivale(?:n)? a|es equivalente a)"),
}
_ASSERT_EQUALITY = {
    language: tuple(re.compile(pattern) for pattern in patterns)
    for language, patterns in _EQUIVALENCE.items()
}


def _alternatives(values) -> str:
    return "|".join(re.escape(value) for value in sorted(values, key=lambda value: (-len(value), value)))


# Counts belong to the named object, not to a shared unit of dimensionless numbers.
_ANSWER_UNITS = {
    **_UNITS,
    **dict.fromkeys(("cup", "cups", "taza", "tazas"), ("cup", 1)),
    **dict.fromkeys(("counter", "counters", "ficha", "fichas"), ("counter", 1)),
}
_ANSWER_UNIT = _alternatives(_ANSWER_UNITS)
_QUANTITY_SUFFIX = re.compile(rf"(.+?)(?:\s+|(?<=\d))({_ANSWER_UNIT})")
_UNIT_END = r"(?![\w/^-]|\s+(?:per|por)\b)"
_ASKED_UNIT = {
    "en": re.compile(rf"\bhow (?:many|much)\s+({_ANSWER_UNIT}){_UNIT_END}|\bin\s+({_ANSWER_UNIT})$"),
    "es": re.compile(rf"\bcu[aá]nt[oa]s?\s+({_ANSWER_UNIT}){_UNIT_END}|\ben\s+({_ANSWER_UNIT})$"),
}


def _numeric_pattern(locale: Locale) -> re.Pattern:
    articles = ("a", "an") if locale == "en" else ("un", "una")
    cardinal = _alternatives(_CARDINAL[locale])
    numerator = _alternatives((*_CARDINAL[locale], *articles))
    denominator = _alternatives(_DENOMINATOR[locale])
    unit = _alternatives(_UNITS)
    return re.compile(
        rf"(?<![\w./])(?:(?P<literal>{_NUMBER})(?![.,]\d)"
        rf"|(?P<numerator>{numerator})(?:\s+|[- ])(?P<denominator>{denominator})"
        rf"|(?P<bare>half|mitad)|(?P<cardinal>{cardinal}))"
        rf"(?:\s*(?P<unit>{unit}))?(?![\w/])"
    )


_PATTERNS = {locale: _numeric_pattern(locale) for locale in ("en", "es")}
_SIDE = rf"{_NUMBER}(?:\s*[+\-−*×÷]\s*{_NUMBER})*"
_EQUATION = re.compile(rf"(?<![\w/]){_SIDE}(?:\s*=\s*{_SIDE})+(?![\w/=]|[.,]\d)")


def _equation_value(text):
    """Evaluate flat rational arithmetic with precedence; never execute source text."""
    first = re.match(rf'\s*({_NUMBER})', text)
    term = _literal(first[1])
    total = Fraction(0)
    position = first.end()
    while position < len(text):
        part = re.match(rf'\s*([+\-−*×÷])\s*({_NUMBER})', text[position:])
        if part is None:
            if text[position:].strip():
                raise ValueError('Unsupported expression')
            break
        symbol, value = part[1], _literal(part[2])
        if symbol in ('*', '×', '÷'):
            term = _OPERATOR[symbol](term, value)
        else:
            total += term
            term = value if symbol == '+' else -value
        position += part.end()
    return total + term


def _literal(value: str) -> Fraction:
    return Fraction(re.sub(r"\s+", "", value).replace("−", "-").replace(",", "."))


def _mentions(text: str, locale: Locale):
    for match in _PATTERNS[locale].finditer(text.casefold()):
        if match["literal"]:
            try:
                value = _literal(match["literal"])
            except (ValueError, ZeroDivisionError):
                continue
        elif match["numerator"]:
            value = Fraction(_CARDINAL[locale].get(match["numerator"], 1),
                             _DENOMINATOR[locale][match["denominator"]])
        elif match["bare"]:
            value = Fraction(1, 2)
        elif match["cardinal"] not in {"one", "uno"} or match["unit"]:
            value = Fraction(_CARDINAL[locale][match["cardinal"]])
        else:
            continue
        unit, factor = _UNITS[match["unit"]] if match["unit"] else ("", 1)
        yield match.start(), match.end(), (value * factor, unit)


def numeric_values(text: str, locale: Locale) -> tuple[tuple[Fraction, str], ...]:
    """Return supported numeric values and normalized unit dimensions in text order."""
    return tuple(value for _, _, value in _mentions(text, locale))


def parse_numeric_answer(text: str, locale: Locale) -> Fraction | None:
    """Parse a standalone number as written or spoken in a supported locale."""
    text = text.strip().casefold().rstrip(".!?")
    if text in _CARDINAL[locale]:
        return Fraction(_CARDINAL[locale][text])
    for start, end, (value, unit) in _mentions(text, locale):
        if start == 0 and end == len(text) and not unit:
            return value
    return None


def parse_quantity_response(response: str, question: str, locale: Locale) -> Fraction | None:
    """Parse a standalone number, optionally with the unit explicitly requested."""
    value = parse_numeric_answer(response, locale)
    if value is not None:
        return value

    response = " ".join(response.casefold().split()).rstrip(".!?")
    suffix = _QUANTITY_SUFFIX.fullmatch(response)
    if suffix is None:
        return None

    question = " ".join(question.casefold().split()).rstrip(".!?")
    requested = {_ANSWER_UNITS[match[1] or match[2]] for match in _ASKED_UNIT[locale].finditer(question)}
    number, unit = suffix.groups()
    if requested != {_ANSWER_UNITS[unit]}:
        return None
    return parse_numeric_answer(number, locale)


def numeric_claim_issues(text: str, locale: Locale) -> tuple[str, ...]:
    """Report explicit, supported false equalities in declarative sentences."""
    issues = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.casefold()):
        if "?" in sentence or "¿" in sentence:
            continue
        for match in _EQUATION.finditer(sentence):
            try:
                values = [_equation_value(side) for side in match[0].split('=')]
                correct = all(value == values[0] for value in values[1:])
            except (ValueError, ZeroDivisionError):
                correct = False
            if not correct:
                issues.append(f"False numeric equality {match[0]}.")
        mentions = tuple(_mentions(sentence, locale))
        if len(mentions) != 2:
            continue
        (_, end, left), (start, end_right, right) = mentions
        between_and_tail = sentence[end:].strip()
        relation = sentence[end:start].strip()
        reversed_relation = locale == "es" and re.search(r"\bson equivalentes\s*$", sentence[:mentions[0][0]])
        if left != right and (
            _ASSERT_EQUALITY[locale][0].fullmatch(between_and_tail.rstrip(".!"))
            or _ASSERT_EQUALITY[locale][1].fullmatch(relation)
            or (reversed_relation and relation == "y" and not sentence[end_right:].strip(".! "))
        ):
            issues.append("The claimed equivalent numeric values differ.")
    return tuple(issues)


def bilingual_numeric_issues(text: Bilingual) -> tuple[str, ...]:
    """Report supported cross-locale number/unit changes and false equalities."""
    issues = []
    english = Counter(numeric_values(text.en, "en"))
    spanish = Counter(numeric_values(text.es, "es"))
    if english != spanish:
        issues.append("English and Spanish quantities or units differ.")
    for locale in ("en", "es"):
        issues.extend(f"{locale}: {issue}" for issue in numeric_claim_issues(text.get(locale), locale))
    return tuple(issues)


_EXPRESSION = re.compile(
    rf"(?<![\w./])(?P<left>{_NUMBER})\s*(?P<op>[+\-−*×÷])\s*"
    rf"(?P<right>{_NUMBER})(?![\w./]|[.,]\d)"
)


def arithmetic_problem(text: str) -> tuple[str, Fraction, Fraction] | None:
    """Normalize a single explicit binary problem for verification and repeat detection."""
    matches = tuple(_EXPRESSION.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    try:
        left, right = _literal(match["left"]), _literal(match["right"])
    except (ValueError, ZeroDivisionError):
        return None
    symbol = {"−": "-", "×": "*"}.get(match["op"], match["op"])
    if symbol in ("+", "*") and left > right:
        left, right = right, left
    return symbol, left, right


def expression_answer(text: str) -> Fraction | None:
    """Evaluate a single explicit binary arithmetic expression, without executing text."""
    problem = arithmetic_problem(text)
    if problem is None:
        return None
    symbol, left, right = problem
    try:
        return _OPERATOR[symbol](left, right)
    except ZeroDivisionError:
        return None
