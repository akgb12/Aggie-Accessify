import json
from pathlib import Path

from a11y_pipeline.capabilities.base import LayoutReviewInput, LayoutReviewOutput
from a11y_pipeline.models.client import ModelClient, ModelMessage, ModelRequest

REVIEW_PROMPT_VERSION = "layout_review_v1"
REVIEW_DEFAULT_MODEL = "claude-sonnet-5-5"


class LayoutReviewCapability:
    # A second reading of a page's structure from its picture. The program's reading comes from
    # where things are drawn; this one comes from how the page looks, and the two are compared.
    def __init__(
        self,
        client: ModelClient,
        model: str = REVIEW_DEFAULT_MODEL,
        max_tokens: int = 1500,
    ) -> None:
        self.client = client
        self.model = model
        self.max_tokens = max(max_tokens, 1500)
        path = Path(__file__).parent / "prompts" / f"{REVIEW_PROMPT_VERSION}.md"
        self.prompt = path.read_text(encoding="utf-8").strip()

    def build_request(self, review_input: LayoutReviewInput) -> ModelRequest:
        context = {
            "blocks": review_input.blocks,
            "reading_order": review_input.order,
            "title": review_input.title,
        }
        text = "Check this page's structure.\n" + json.dumps(context, ensure_ascii=False)
        return ModelRequest(
            model=self.model,
            system=self.prompt,
            messages=[ModelMessage(role="user", text=text, image_png=review_input.image_png)],
            output_schema=LayoutReviewOutput,
            prompt_version=REVIEW_PROMPT_VERSION,
            element_id=review_input.element_id,
            max_tokens=self.max_tokens,
        )

    def review(self, review_input: LayoutReviewInput) -> LayoutReviewOutput | None:
        # The model's reading of the page, or None when it gives no usable answer twice
        request = self.build_request(review_input)
        numbers = sorted(block["number"] for block in review_input.blocks)
        for _attempt in range(2):
            try:
                response = self.client.complete_structured(request)
                output = LayoutReviewOutput.model_validate(
                    response.output.model_dump(mode="python")
                )
            except (TypeError, ValueError):
                continue
            if sorted(block.number for block in output.blocks) == numbers:
                return output
        return None
