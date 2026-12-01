---
name: qualtrics-qsf-builder
description: Build an importable Qualtrics survey file (.qsf) from a study description or protocol by writing a survey spec and running a deterministic builder that copies every question from the user's own Qualtrics export, then verify it with self-checks.
---

# Building a Qualtrics survey file (.qsf)

A .qsf file is JSON. It can be generated, but only if every question copies the
structure Qualtrics itself exports. Never write question payloads from memory.

The work is split in two:

1. **You** turn the user's material into a **survey spec** (`spec.json`). This is the
   judgment step: what each screen shows, which type, which order, which conditions.
2. **A script** (`scripts/build_qsf.py`) turns the spec plus a **template export** into
   the .qsf, runs the self-checks and writes a build report. You never edit the .qsf
   by hand. To change the survey, change the spec and rebuild.

Paths below are relative to this skill's folder.

## 1. Gather the inputs

- **The study content.** Any form is enough: a protocol with numbered screens, a
  methods section, a list of measures, or a plain description. If it is loose, first
  agree on a screen-by-screen list with the user (what each screen shows, answer type,
  required or not, which condition sees it).
- **Read all of it, including figures.** Text extraction (`pdftotext`) drops images, and
  flow charts of the survey are often images. Look at every figure and page image that
  could hold the flow. A Qualtrics print preview (PDF) shows questions but no display
  logic, branches, required settings, page breaks or survey options: treat all of those
  as open questions for the user, never as known.
- **A template export.** `templates/template.qsf` works for any survey: it holds every
  supported question type, was made from public-domain Qualtrics exports and has been
  import-tested. If the user has their own export (an older survey, or a small one with
  one question of each type, see `templates/README.md`), prefer it, because it carries
  their account's settings.
- **Language and direction.** Use the Qualtrics language code. Right-to-left is set
  automatically for Arabic, Hebrew, Persian and Urdu.
- **Survey options and the end of the survey**: back button, save and continue,
  progress bar, anonymized responses, partial data, and whether the survey ends with a
  redirect (for example a participant-pool completion link).

## 2. Write the spec

Read `reference/spec_format.md` before writing a spec. Copy the shape of
`examples/basic_en/spec.json`. For gendered languages see `examples/gender_he/`, for
loops, display logic, random order and the other less common features see
`examples/showcase_en/`. Rules:

- **Do not invent content.** Use the user's wording for every instruction, item,
  choice, anchor and scale label. Do not complete a scale, add items, translate, or
  "improve" wording. Anything missing becomes a placeholder `[[...]]` (in the survey's
  language), for example `[[TODO: number of credits]]`. Anything you had to decide
  (an order, a question type, required or not, when the source is silent) goes into
  `notes`, so it appears in the report.
- **Required answers**: only where the source says so. When it is silent, leave the
  question not required (do not pick `"request"` on your own) and ask the user.
- **Tags** are the column names in the data file. Use short, stable names that say
  what was measured (`belief_pre`, `age`). Never reuse a tag.
- **Blocks** are pages or groups of pages. Several sliders or matrix rows that share a
  stem are one question with several items.
- **Conditions**: a randomizer that sets an embedded field, then one branch per
  condition (see the spec reference). The condition then appears in the data.
- **Exits**: a branch with `{"end": "default"}` right after the question that decides
  it (no consent, failed reading check). Show nothing else before the exit.
- **Data column names**: give matrix rows `item_tags` (for example `mood_happy`).
  Rows whose text varies by variant need them, or the data file shows token codes as
  column names.
- **Minimum or maximum time on a page** ("write for at least 3 minutes"): a `timer` on
  that page with `min_seconds` or `max_seconds`.
- **Gendered or otherwise varying text**: use `variants`. Write each text once per
  variant. The builder diffs them word by word into tokens. If the word counts differ,
  rephrase with the user, or make two questions and branch between them. If you derive
  a form the user did not write (for example a feminine adjective), list it in the notes
  so the user can check it.
- **Piping**: `{{answer:tag}}` for a text answer, `{{field:name}}` for embedded data.
  Never write QIDs.
- **Repeated stimuli** (the same questions for each of several items): one block with a
  `loop` and `{{loop:N}}` fields, instead of copying the block.
- **Per-question options**: `randomize_choices` only where the source says the order is
  random. `show_if` for a question that depends on an earlier answer. It must be on a
  later page than that answer.
- **Editing an existing survey**: convert it with `scripts/qsf_to_spec.py`. Keep the
  choice ids it writes, because they are the codes in the existing data. If it reports
  JavaScript, ask the user before using `--drop-javascript`, and list what was removed.

## 3. Build and check

```
python3 scripts/build_qsf.py spec.json --template templates/template.qsf --out OUT/survey.qsf
```

- Exit 0: built, all checks passed. Exit 1: built, but the self-checks found errors
  (fix the spec). Exit 2: the spec or template is unusable (the message says what to
  fix, including which question type the template lacks). Exit 3: only with
  `--strict`, placeholders are left.
- The report (`OUT/survey.report.md`) lists the template source of each question
  type, every open placeholder, your notes, and the self-check results.
- `scripts/check_qsf.py any.qsf` runs the self-checks on any .qsf (also on one the
  user edited in Qualtrics and exported again).
- `scripts/diff_qsf.py old.qsf new.qsf` shows what changed between two versions
  (questions, blocks, flow, tokens), ignoring internal IDs. Use it after every rebuild
  and report the changes.
- `scripts/qsf_to_spec.py survey.qsf --out spec.json` turns an existing survey into a
  spec, to edit it through the spec.
- `scripts/profile_qsf.py survey.qsf` lists everything an existing survey uses and every
  feature that would stop a conversion. Run it first and tell the user what cannot be
  carried over before converting.

If the user's own template lacks a type, add the bundled one as a second template
(`--template THEIRS.qsf --template templates/template.qsf`): the first file supplies the
survey settings, and each question type comes from the first file that has it. Never work
around a missing type by changing the `Selector` of another type.

## 4. Self-checks (run by the scripts)

1. The file is JSON with the template's top-level structure and element kinds.
2. Every question is in exactly one block, every block is in the flow, every flow
   reference exists.
3. Question IDs, data export tags, block IDs and flow IDs are unique.
4. Every embedded-data token used in text, branches or the redirect is defined in the flow.
5. Piped answers refer to existing questions shown earlier.
6. Branch conditions point to existing questions and choices. Multi-condition branches
   use Qualtrics' own spelling `Conjuction`.
7. Open placeholders are listed.

You check one thing yourself: compare the screens in the source with the blocks and
questions produced, and explain every difference in the summary.

## 5. Hard rules

- Never import into a live Qualtrics account and never ask for account credentials.
  Write the file to disk. The user imports it, previews it, and reports back. If an
  import fails, ask for the exact error message and fix the spec or the template.
- Keep the spec next to the output, so changes are rebuilt instead of patched.
- Do not change the user's source documents without asking.
- Do not put personal names in files that will be committed to a shared repository.

## 6. What to tell the user at the end

One short summary: file locations (spec, .qsf, report), the number of questions and
blocks, the flow in one line, every open placeholder, the decisions you made that the
source did not settle, and the next step: import into Qualtrics, preview every path
(each condition, each variant, each exit), and fill in the placeholders.
