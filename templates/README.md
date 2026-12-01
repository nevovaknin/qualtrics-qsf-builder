# Template exports

`build_qsf.py` never writes a question payload from memory. It copies each question
from a template: a `.qsf` file exported from Qualtrics. This folder has a ready one,
`template.qsf`, which is all you need. The rest of this page explains where it came
from and how to make your own if you want to.

## Your own template (optional)

The bundled `template.qsf` (below) covers every question type, so this is only worth
doing if you want your survey to start from your own account's settings.

1. In Qualtrics, create a new empty survey.
2. Add one question of each type your study needs. The full set the builder knows:

   | spec type | in the Qualtrics editor |
   |---|---|
   | `text` | Text / Graphic, Text |
   | `short_text` | Text entry, Single line |
   | `essay` | Text entry, Essay text box |
   | `long_text` | Text entry, Multiple lines |
   | `single` | Multiple choice, allow one answer, vertical |
   | `multi` | Multiple choice, allow multiple answers, vertical |
   | `sliders` | Slider (horizontal) |
   | `matrix` | Matrix table, Likert, single answer |
   | `timer` | Timing |
   | `form` | Text entry, Form |
   | `browser_info` | Meta info question |
   | `layout: horizontal` | Multiple choice, one answer, horizontal |
   | `layout: dropdown` | Multiple choice, one answer, dropdown list |
   | `layout: columns` | Multiple choice, one answer and multiple answers, column position |

   Only the types your study uses are needed, but a template with all of them serves
   every future study. The content does not matter: leave the default text.
3. Export it: Survey, Tools, Import/Export, Export survey. This gives a `.qsf` file.
4. Optional, to share the template with others: run
   `python3 scripts/strip_template.py your_export.qsf --out templates/my_template.qsf`.
   It keeps one question per type, replaces all text with neutral labels and replaces
   survey, owner and brand identifiers. Read the list of strings it prints before you
   share the file.

Any existing export of yours also works as a template, as long as it has every type
you need. Pass several exports with repeated `--template` flags. The first file
supplies the survey-level parts (survey options, header), and each question type is
taken from the first file that has it.

## The bundled file: `template.qsf`

This is a ready template with all 15 question types the builder supports, so you can
start without making your own. It was made with `strip_template.py` from three surveys
that published studies shared on OSF under CC0, so it's in the public domain: the Many
Labs 2 survey files (two slates) and a survey on statistical practice in psychology.
Every question's text, choices and labels were replaced with neutral placeholders
("Template question", "Choice 1"), so nothing from those studies is left except
Qualtrics' own structure. A test checks that the file contains no other text.

It has been imported into Qualtrics, on its own and as surveys built from it that use
every type. Getting there took a few rounds, and the lessons are built into the scripts
now:

- Qualtrics refuses a file whose brand (`SurveyBrandID`) is empty, with the message
  "Something went wrong and the project wasn't created". Any name works, even a made-up
  one, so the template uses `qsftemplate`. `check_qsf.py` reports an empty brand.
- The browser info question has to keep Qualtrics' own labels (Browser, Version,
  Operating System and so on). With renamed labels the import fails. `check_qsf.py`
  reports that too.
- The template uses Qualtrics' dynamic theme. The built-in classic skins also import,
  but Qualtrics stops supporting them in January 2027.

The logo and colors you see after importing come from your own Qualtrics account, not
from the file.

Your own export is still the better choice when you have one, because it carries your
account's settings. Pass it with `--template`. The tests and the examples use
`templates/template.qsf`; if you replace it, rebuild the examples (see the main README).
