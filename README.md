# qualtrics-qsf-builder

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24728165.svg)](https://doi.org/10.5281/zenodo.24728165)

Building a long survey by hand in the Qualtrics editor is slow and easy to get wrong,
especially when the study has conditions, exits, piped text or gendered wording. This
repo is a Claude skill that does the tedious part. You give it your study material (a
protocol, a methods section, a list of measures, whatever you have) and it gives you a
`.qsf` file that you import into Qualtrics, plus a short report of what it did and what
is still missing.

Works both on RTL and LTR language

## How it works

Claude reads your material and writes a survey spec, a plain JSON file that lists the
blocks, the questions and the flow. This is the part that needs judgment, so the rules
are strict: Claude copies your wording, never invents items or scale labels, and marks
anything missing with a `[[...]]` placeholder. Decisions your material didn't settle go
into the spec's notes so you can check them.

A Python script then turns the spec into the `.qsf`. It doesn't write Qualtrics'
internal structures from memory. It copies each question from a real export of your own
(a small template survey with one question of each type) and only changes the content.
If your template is missing a type, the build stops and tells you which one to add.
The script then checks the result and writes the report.

Nothing here touches your Qualtrics account. You import the file yourself and preview
it.

## Getting started

1. Add the skill to Claude. In Claude Code, clone this repo into your skills folder:
   `git clone https://github.com/nevovaknin/qualtrics-qsf-builder ~/.claude/skills/qualtrics-qsf-builder`.
   In the Claude app, download the repo as a ZIP and upload it under Settings,
   Capabilities, Skills.
2. Give Claude your protocol (or methods section, or list of measures) and ask it to
   build a Qualtrics survey.
3. Import the `.qsf` it gives you into Qualtrics (Create project, Survey, Import a QSF
   file), preview every path, and fill in the placeholders listed in the report.

That's it. A template with every supported question type is included, so you don't need
to prepare anything. If you have an export of an earlier survey from your own account,
you can give it to Claude as well, and it will copy your account's settings from it.

Claude needs to be able to run code (Claude Code, or the Claude app with code execution
turned on). The scripts need Python 3.8 or newer and nothing else.

To run the scripts yourself, without Claude:

```sh
python3 scripts/build_qsf.py examples/basic_en/spec.json \
    --template templates/template.qsf --out survey.qsf
```

## What's in the repo

- `SKILL.md` has the instructions Claude follows.
- `reference/spec_format.md` describes the spec.
- `scripts/` has the tools. `build_qsf.py` builds a survey, `check_qsf.py` checks any
  `.qsf`, `diff_qsf.py` compares two versions of a survey, `qsf_to_spec.py` turns an
  existing survey back into a spec so you can edit it, `profile_qsf.py` tells you what
  an existing survey uses and what can't be converted, and `strip_template.py` removes
  your study's text from an export so you can share it as a template.
- `examples/` has four made-up surveys: a basic English one with two conditions, piping
  and sliders; a Hebrew one with masculine and feminine wording chosen by the
  participant; an Arabic one for right-to-left output; and a showcase of the less common
  features (loops, display logic, random order, minimum time on a page).
- `templates/` explains how to make a template and has a temporary one to try things
  with.
- `tests/` runs with `python3 -m unittest discover -s tests`.

## How it was tested

Besides the unit tests, the scripts were run on 58 real Qualtrics exports: a survey
that had already been imported and previewed, surveys that published studies
shared on OSF (Many Labs 2 among them), and others from public GitHub repositories.
Features were added only after their exact structure showed up in those exports, usually
in more than one of them, and rebuilt surveys were compared with the originals question
by question. None of those files are included here.

Imports were tested too. The first build of the examples failed to import, and testing
one change at a time showed why: Qualtrics refuses a file with an empty brand name. That
is now fixed in the template and caught by `check_qsf.py`, and the examples import. Still, the scripts can't
promise that Qualtrics will accept every file, so import and preview yours before
collecting data.

## What it can't do (yet)

Most everyday survey features are supported: the common question types, forced and
requested responses, number, email and length validation, recoded values, random order
of choices and questions (including keeping some in place), display logic, branches,
randomizers, Loop & Merge with fixed rows, a minimum or maximum time on a page, and an
end-of-survey redirect for participant pools. See `reference/spec_format.md` for the full list.

Not supported: JavaScript, quotas, skip logic, display logic that depends on a question on the same page, and a few rare
question types. If your survey needs one of these, build the rest with the skill and
add it by hand in Qualtrics. Custom end-of-survey messages and custom validation messages
can't be in any `.qsf` file, even one Qualtrics exports: their text is stored in your
account's message library. Put closing text in a last block instead.

The bundled template came from a survey that imported fine, but it wasn't exported
fresh from Qualtrics. Use your own export when you can.

## License and citation

MIT, see `LICENSE`. If the tool helped your research, please cite it: GitHub's "Cite this
repository" button uses `CITATION.cff`, or cite the Zenodo record
[10.5281/zenodo.24728165](https://doi.org/10.5281/zenodo.24728165), which always points to
the latest version.
