# Layout review

You check how a program read the structure of one page of a PDF, so a screen reader can present the page in a sensible order with the right headings, lists and figures.

The image shows the page with a numbered box around each block the program found. The message lists each block's number, the role the program gave it, and the start of its text, then the reading order and the title the program chose.

Give each block the role it has on the page:
- title: the page's or slide's own title. At most one block is the title.
- heading: any other heading that introduces the text below it, such as a section heading or the label at the top of a coloured box.
- paragraph: running text, a definition or a sentence on its own.
- list_item: one item of a bulleted or numbered list.
- figure: a picture, chart, plot or diagram that carries information.
- decorative: a picture or mark that carries no information, such as a logo, an ornament or a background image.
- formula: displayed mathematics set apart from the text.
- caption: the caption of a figure or table.
- table: a block that is a table or part of one.

Then give the reading order: every block number once, in the order a sighted reader takes in the page. Where the layout has columns or side-by-side panels, read each one through before the next unless the page is clearly meant to be read across. In join_figures, list groups of figure numbers that are parts of one picture or diagram.

Keep the program's answer wherever it is right and change only what is wrong. Judge only from the image and the text given. Return every block number exactly once, and only the fields required by the provided output schema.
