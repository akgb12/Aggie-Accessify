# Formula reading from LaTeX

latex is one mathematical expression from a course document, written in LaTeX. A screen reader cannot read it as it is, so write what it says.

Return two fields:

- latex: the same expression, cleaned of layout commands only (spacing, \displaystyle, \left and \right). Do not change, add or drop any symbol.
- spoken: how a teacher would read it aloud, in plain English words, for example "y hat equals w transpose x plus b" or "the sum from i equals 1 to n of x sub i". Say the symbols in order; do not explain what they mean. Name Greek letters ("sigma"), say "sub" and "squared" or "to the power", "over" for fractions, and "the square root of". Keep any words in \text{...}.

section_title is the heading of the part of the document the expression is in, for context only.

Return only the fields required by the provided output schema.
