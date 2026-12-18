"""Labelled deterministic fixtures for laptop simulation."""
import io
import wave
from dataclasses import replace

from .contracts import (
    Bilingual, Clip, Lesson, LessonPackV1, Option, Question, ServiceError, Source, Span,
)

FRACTIONS = "One half is one of two equal parts. Two quarters equal one half."
GARDEN = "Mint grows leaves. Its leaves have a mint scent."


def fixture_pack(two_levels=True, garden=False):
    source = Source.create("input", GARDEN if garden else FRACTIONS)
    split = source.text.index(".") + 1
    first = Span(source.id, 0, split, source.text[:split])
    second = Span(source.id, split + 1, len(source.text), source.text[split + 1:])
    first_es, second_es = (
        ("La menta tiene hojas.", "Sus hojas tienen olor a menta.")
        if garden else
        ("Un medio es una de dos partes iguales.", "Dos cuartos equivalen a un medio.")
    )

    def clip(id, span, es):
        return Clip(id, Bilingual(span.quote, es), Bilingual(f"{id}-en.wav", f"{id}-es.wav"), (span,))

    basic = Lesson("basic", 1, Bilingual("Mint", "Menta") if garden else Bilingual("Halves", "Medios"),
                   (clip("intro", first, first_es),), clip("basic-hint", first, first_es))
    questions = ()
    lessons = (basic,)
    if two_levels and not garden:
        prompts = (
            ("How many equal parts make the whole?", "¿Cuántas partes iguales forman el entero?",
             "2", "3", first),
            ("How many quarters equal one half?", "¿Cuántos cuartos equivalen a un medio?",
             "2", "4", second),
            ("What fraction equals two quarters?", "¿Qué fracción equivale a dos cuartos?",
             "1/2", "1/4", second),
        )
        questions = tuple(
            Question(f"q{i}", Bilingual(en, es), (
                Option("a", Bilingual(correct, correct)), Option("b", Bilingual(wrong, wrong)),
            ), "a", (span,))
            for i, (en, es, correct, wrong, span) in enumerate(prompts, 1)
        )
        lessons += (Lesson(
            "advanced", 2, Bilingual("Equivalent fractions", "Fracciones equivalentes"),
            (clip("compare", second, second_es), clip("recap", first, first_es)),
            clip("advanced-hint", second, second_es), "basic",
        ),)
    return LessonPackV1("garden" if garden else "fractions", "fixture-v1" if questions else "fixture-basic-v1",
                        (source,), 2 if questions else 1, questions, lessons)


class FixturePorts:
    def generate(self, source, locales):
        if source.text not in {FRACTIONS, GARDEN, FRACTIONS.split(".")[0] + "."}:
            raise ServiceError("unsupported_fixture")
        pack = fixture_pack(two_levels=source.text == FRACTIONS, garden=source.text == GARDEN)
        if pack.sources != (source,):
            lesson = pack.lessons[0]
            span = Span(source.id, 0, len(source.text), source.text)
            lesson = replace(lesson, clips=(replace(lesson.clips[0], evidence=(span,)),),
                             hint=replace(lesson.hint, evidence=(span,)))
            pack = replace(pack, sources=(source,), lessons=(lesson,))
        return pack

    def verify(self, pack):
        return True

    def transcribe(self, audio, locale):
        return audio.decode()

    def synthesize(self, text, locale):
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(1600))
        return output.getvalue()

    def hint(self, evidence, question, locale):
        return evidence[0].quote if locale == "en" else "Dos cuartos equivalen a un medio."

    def verify_hint(self, evidence, hint, locale):
        return True
