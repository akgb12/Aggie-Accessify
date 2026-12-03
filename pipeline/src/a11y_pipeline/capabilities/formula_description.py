import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from a11y_pipeline.capabilities.base import (
    CapabilityResult,
    FigureDescriptionInput,
    FormulaDescriptionOutput,
)
from a11y_pipeline.ir.models import HistoryEntry, Patch
from a11y_pipeline.models.client import ModelClient, ModelMessage, ModelRequest

FORMULA_PROMPT_VERSION = "formula_description_v1"
# For a formula whose LaTeX source is known, as in Markdown, read from the source with no picture
FORMULA_SOURCE_PROMPT_VERSION = "formula_source_v1"
FORMULA_DEFAULT_MODEL = "claude-sonnet-5-5"
# A reading is kept only when it holds this share of the letters and digits the PDF stores for
# the formula, and this share of its own letters and digits are ones the PDF stores
MIN_DRAWN_RECALL = 0.7
MIN_READ_PRECISION = 0.6
# Too few stored symbols to check a reading against
MIN_CHECKABLE_SYMBOLS = 3
MAX_SPOKEN_CHARACTERS = 600

GREEK = {
    "alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa",
    "lambda", "mu", "nu", "xi", "omicron", "pi", "rho", "sigma", "tau", "upsilon", "phi",
    "chi", "psi", "omega",
}  # fmt: skip
# LaTeX names for the same letters
GREEK_VARIANTS = {"varepsilon": "epsilon", "vartheta": "theta", "varphi": "phi", "varrho": "rho",
                  "varsigma": "sigma", "varpi": "pi", "varkappa": "kappa"}  # fmt: skip
# Macros drawn as their own name, such as "log" and "arg max"
OPERATOR_NAMES = {
    "arg", "max", "min", "argmax", "argmin", "log", "ln", "lg", "exp", "sin", "cos", "tan",
    "cot", "sec", "csc", "sinh", "cosh", "tanh", "lim", "liminf", "limsup", "sup", "inf",
    "det", "dim", "ker", "deg", "gcd", "hom", "Pr", "mod", "bmod", "pmod",
}  # fmt: skip
# Macros whose braced argument is words or letters drawn as they are
KEEP_ARGUMENT = re.compile(r"\\(?:text\w*|math\w*|operatorname|boldsymbol|bm)\s*\{")
# Environment names and column layouts, which draw nothing
ENVIRONMENT = re.compile(r"\\begin\s*\{(?:array|tabular)\}\s*\{[^}]*\}|\\(?:begin|end)\s*\{[^}]*\}")


class FormulaDescriptionCapability:
    # A formula's maths read from its picture, as LaTeX and as words, and kept only when its
    # letters and digits match the ones the PDF stores for it
    def __init__(
        self,
        client: ModelClient,
        model: str = FORMULA_DEFAULT_MODEL,
        max_tokens: int = 600,
        prompt_path: Path | None = None,
    ) -> None:
        self.client = client
        self.model = model
        self.max_tokens = min(max(max_tokens, 400), 800)
        if prompt_path is None:
            prompt_path = Path(__file__).parent / "prompts" / f"{FORMULA_PROMPT_VERSION}.md"
        self.prompt = prompt_path.read_text(encoding="utf-8").strip()
        source_prompt = Path(__file__).parent / "prompts" / f"{FORMULA_SOURCE_PROMPT_VERSION}.md"
        self.source_prompt = source_prompt.read_text(encoding="utf-8").strip()

    def build_request(
        self, capability_input: FigureDescriptionInput, problem: str | None = None
    ) -> ModelRequest:
        if capability_input.source_code is not None and not capability_input.image_png:
            return self._source_request(capability_input, problem)
        context = {
            "drawn_text": " ".join(capability_input.rendered_text or capability_input.image_text),
            "slide_title": capability_input.slide_title or "",
            "nearby_text": capability_input.nearby_text,
        }
        text = "Read this formula aloud using the following context.\n"
        text += json.dumps(context, ensure_ascii=False, sort_keys=True)
        if problem:
            text += f"\nYour earlier reading was not used: {problem}"
        return ModelRequest(
            model=self.model,
            system=self.prompt,
            messages=[
                ModelMessage(role="user", text=text, image_png=capability_input.image_png or None)
            ],
            output_schema=FormulaDescriptionOutput,
            prompt_version=FORMULA_PROMPT_VERSION,
            element_id=capability_input.element_id,
            max_tokens=self.max_tokens,
        )

    def _source_request(
        self, capability_input: FigureDescriptionInput, problem: str | None
    ) -> ModelRequest:
        context = {
            "latex": capability_input.source_code or "",
            "section_title": capability_input.slide_title or "",
        }
        text = "Read this formula aloud.\n"
        text += json.dumps(context, ensure_ascii=False, sort_keys=True)
        if problem:
            text += f"\nYour earlier reading was not used: {problem}"
        return ModelRequest(
            model=self.model,
            system=self.source_prompt,
            messages=[ModelMessage(role="user", text=text)],
            output_schema=FormulaDescriptionOutput,
            prompt_version=FORMULA_SOURCE_PROMPT_VERSION,
            element_id=capability_input.element_id,
            max_tokens=self.max_tokens,
        )

    def run(
        self,
        capability_input: FigureDescriptionInput,
        run_id: str,
        round_number: int = 0,
    ) -> CapabilityResult:
        # One retry, told what was wrong, for a reading that does not match the stored text
        drawn = " ".join(capability_input.rendered_text)
        input_tokens = 0
        output_tokens = 0
        cost_usd = 0.0
        problem: str | None = None
        for _attempt in range(2):
            request = self.build_request(capability_input, problem)
            try:
                response = self.client.complete_structured(request)
                input_tokens += response.input_tokens
                output_tokens += response.output_tokens
                cost_usd += response.cost_usd
                output = FormulaDescriptionOutput.model_validate(
                    response.output.model_dump(mode="python")
                )
            except (TypeError, ValueError):
                problem = "it did not follow the output schema."
                continue
            spoken = " ".join(output.spoken.split())
            latex = " ".join(output.latex.split())
            if not spoken or len(spoken) > MAX_SPOKEN_CHARACTERS:
                problem = "the spoken reading was empty or too long."
                continue
            if capability_input.source_code is not None:
                matches = latex_symbols(latex) == latex_symbols(capability_input.source_code)
            else:
                matches = reading_matches(latex, drawn)
            if not matches:
                problem = (
                    f"its letters and digits ({latex!r}) do not match the formula's stored "
                    f"text ({drawn!r}). Read only what is drawn."
                )
                continue
            history = HistoryEntry(
                run_id=run_id,
                round=round_number,
                change="Read formula aloud",
                by="model",
                model=self.model,
                prompt_version=FORMULA_PROMPT_VERSION,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd,
            )
            patches = [
                Patch(
                    element_id=capability_input.element_id,
                    path=path,
                    value=value,
                    by="model",
                    round=round_number,
                    note="Read formula aloud",
                )
                for path, value in (
                    ("accessibility.alt_text", spoken),
                    ("attrs.latex", latex),
                    ("accessibility.status", "model_generated"),
                )
            ]
            return CapabilityResult(patches=patches, history=history)
        # The formula keeps the text the PDF stores for it
        failed = Patch(
            element_id=capability_input.element_id,
            path="accessibility.status",
            value="failed",
            by="model",
            round=round_number,
            note=f"Formula reading not used: {problem}",
        )
        return CapabilityResult(patches=[failed], history=None)


def reading_matches(latex: str, drawn: str) -> bool:
    # The letters, digits and Greek letters of the reading against those the PDF stores. The
    # stored text has them all, out of order, and misses only symbols drawn as lines
    stored = drawn_symbols(drawn)
    if sum(stored.values()) < MIN_CHECKABLE_SYMBOLS:
        return True
    read = latex_symbols(latex)
    if not read:
        return False
    shared = sum((stored & read).values())
    return (
        shared / sum(stored.values()) >= MIN_DRAWN_RECALL
        and shared / sum(read.values()) >= MIN_READ_PRECISION
    )


def drawn_symbols(text: str) -> Counter[str]:
    # Accents are dropped ("ŷ" is a y), and Computer Modern's maps-to arrow, which PDFs often
    # store as "7→", is not a seven
    symbols: Counter[str] = Counter()
    for character in unicodedata.normalize("NFKD", text.replace("7→", "→")):
        name = _greek_name(character)
        if name:
            symbols[name] += 1
        elif character.isascii() and character.isalnum():
            symbols[character.casefold()] += 1
    return symbols


def latex_symbols(latex: str) -> Counter[str]:
    text = KEEP_ARGUMENT.sub("{", ENVIRONMENT.sub(" ", latex))
    symbols: Counter[str] = Counter()

    def macro(match: re.Match[str]) -> str:
        name = match.group(1)
        name = GREEK_VARIANTS.get(name, name)
        if name.casefold() in GREEK:
            symbols[name.casefold()] += 1
        elif name in OPERATOR_NAMES:
            return " mod " if name.endswith("mod") else f" {name} "
        return " "

    text = re.sub(r"\\([A-Za-z]+)", macro, text)
    symbols.update(drawn_symbols(text))
    return symbols


def _greek_name(character: str) -> str | None:
    if character == "\u00b5":
        return "mu"
    try:
        name = unicodedata.name(character)
    except ValueError:
        return None
    if not name.startswith("GREEK") or "LETTER" not in name:
        return None
    word = name.rsplit(" ", 1)[-1].casefold()
    word = {"lamda": "lambda", "final": "sigma"}.get(word, word)
    return word if word in GREEK else None
