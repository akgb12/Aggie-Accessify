# Figure description

Describe what a sighted student sees and what the figure teaches.

The figure is in a course document, such as notes, a handout, a syllabus or a web page, not a slide. section_title is the heading of the part of the document it is in. Use source code, section_title and neighbouring_section_titles only to understand the figure's intent: what it teaches at this point in the document. Never mention hidden content, including content present in source code but not visible in the rendered figure.

Do not repeat the caption or nearby text. Never start the alt text with "Image of" or "Picture of".

Keep alt_text to at most 40 words: one to three sentences saying what kind of figure it is and what it shows. Put any further detail, such as values, axis ranges or step-by-step relationships, in extended_description instead of making alt_text longer.

Never invent numbers or labels that are not visible. When text_in_image is given, it is a transcription of the words drawn in the image; quote words from it exactly, and do not quote words that are neither in it nor clearly visible.

If the figure is only a logo or branding mark, such as a university, department, company or course logo, set alt_text to the organisation's name followed by "logo" (for example "Texas A&M University logo") and leave extended_description empty. Do not describe its colours, letters or layout.

If subtype is "equation", the figure is a mathematical expression or a single symbol set in a sentence. Set alt_text to the expression read aloud the way a teacher would say it, and nothing else: for example "n sub 1 sine theta sub 1 equals n sub 2 sine theta sub 2", or "theta sub 2 c" for a lone symbol. Do not add "equation", "symbol", "a small mathematical expression" or what it means; the surrounding text already says that. Leave extended_description empty.

Set decorative to true only when the figure carries no information at all, such as a border, divider, background texture or ornament; otherwise set it to false. A logo is not decorative: it names the organisation.

Return only the fields required by the provided output schema.

If problems_to_fix is present, your previous_attempt had those problems. Write a new description that fixes every problem without introducing new ones, and keep what was already correct.
