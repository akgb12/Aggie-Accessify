# Formula description

The image shows one mathematical expression from a lecture page. A screen reader cannot read the drawn maths, so write what it says.

Return two fields:

- latex: the expression exactly as drawn, in LaTeX, without surrounding dollar signs. Include every symbol, subscript, superscript and any words drawn with it. Do not simplify, complete or correct it.
- spoken: how a teacher would read it aloud, in plain English words, for example "y hat equals w transpose x plus b" or "the sum from i equals 1 to n of x sub i". Say the symbols in order; do not explain what they mean. Name Greek letters ("sigma"), say "sub" and "squared" or "to the power", "over" for fractions, and "the square root of". Keep any words drawn with the expression.

drawn_text is the text the PDF stores for this expression. It holds the right letters and digits but often in the wrong order, and it can miss symbols drawn as lines, such as fraction bars and root signs. Use it to confirm what you read in the image; never add symbols that neither the image nor drawn_text shows.

slide_title and nearby_text are the words around the expression, for context only.

Return only the fields required by the provided output schema.
