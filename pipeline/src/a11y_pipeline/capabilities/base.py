from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from a11y_pipeline.ir.models import HistoryEntry, Patch


class FigureDescriptionInput(BaseModel):
    element_id: str
    subtype: str
    image_png: bytes
    source_code: str | None
    visible_labels: list[str]
    slide_title: str | None
    nearby_text: list[str]
    # Words drawn in the figure, used to check a description; never sent to the model
    rendered_text: list[str] = []
    # Set only when repairing: the earlier attempt and what was wrong with it
    previous_alt: str | None = None
    previous_extended: str | None = None
    problems: list[str] = []
    # Titles of nearby slides: context for a slide title or for what a figure teaches
    other_titles: list[str] = []
    # A transcription of the words drawn in the image, from the text inventory
    image_text: list[str] = []
    # A Word document's outline step: lines that may be headings, existing headings, and words
    # marked as another language, each with its id
    outline: dict[str, Any] = {}
    # Whether the figure is on a slide or in a document (pages, sections of notes or a web
    # page); slide_title is then the heading of the section it is in
    material: Literal["slides", "document"] = "slides"


class FigureDescriptionOutput(BaseModel):
    alt_text: str
    extended_description: str | None = None
    decorative: bool = False


class SlideTitleOutput(BaseModel):
    title: str


class FormulaDescriptionOutput(BaseModel):
    # The formula as drawn, and how it is read aloud
    latex: str
    spoken: str


class OutlineHeading(BaseModel):
    id: str
    # 1 to 6 for a heading; 0 for a line that is not one
    level: int


class DocumentOutlineOutput(BaseModel):
    headings: list[OutlineHeading] = []
    english_runs: list[int] = []
    title: str = ""


class QuoteResult(BaseModel):
    quote: str
    written: bool


class QuoteCheckOutput(BaseModel):
    results: list[QuoteResult]


class TextInventoryOutput(BaseModel):
    text: list[str]


@dataclass(frozen=True)
class CapabilityResult:
    patches: list[Patch]
    history: HistoryEntry | None


class FigureJudgeInput(BaseModel):
    element_id: str
    image_png: bytes
    alt_text: str
    extended_description: str | None = None
    slide_title: str | None = None
    material: Literal["slides", "document"] = "slides"


class FigureJudgeOutput(BaseModel):
    verdict: Literal["good", "needs_work", "bad"]
    # Details the description states that the image does not show
    invented: list[str] = []
    # Important things the image shows that the description leaves out
    missing: list[str] = []


LayoutRole = Literal[
    "title",
    "heading",
    "paragraph",
    "list_item",
    "figure",
    "decorative",
    "formula",
    "caption",
    "table",
]


class LayoutReviewInput(BaseModel):
    # One page drawn with a numbered box on each block the layout rules found, and what the
    # rules said about each block
    element_id: str
    image_png: bytes
    blocks: list[dict[str, Any]]
    order: list[int]
    title: int | None = None


class ReviewedBlock(BaseModel):
    number: int
    role: LayoutRole


class LayoutReviewOutput(BaseModel):
    blocks: list[ReviewedBlock]
    # Every block number in the order the page is read
    order: list[int]
    # Groups of figure numbers that are parts of one figure
    join_figures: list[list[int]] = []
