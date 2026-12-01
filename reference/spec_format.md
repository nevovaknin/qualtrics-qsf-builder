# Survey spec format (spec_version 1)

A spec is one JSON file. It holds the content and the flow of a survey, and nothing
about Qualtrics' internal structure: `scripts/build_qsf.py` adds that from a template
export. Full examples: `examples/basic_en/spec.json` (left to right, text variants,
piping, two conditions) and `examples/arabic_rtl/spec.json` (right to left, And/Or
branches, a group with blocks in random order).

```json
{
  "spec_version": 1,
  "survey": {...},
  "variants": {...},          // optional
  "embedded_data": [...],
  "notes": [...],             // optional, copied into the build report
  "blocks": [...],
  "flow": [...]
}
```

## survey

| key | meaning |
|---|---|
| `name` | survey name and title (required) |
| `language` | Qualtrics language code, for example `EN`, `HE`, `AR`, `ES-ES`, `DE`. Default `EN` |
| `direction` | `ltr` or `rtl`. Default: `rtl` for AR, HE, FA, UR, PS, YI, else `ltr`. With `rtl` every question text is wrapped in `<div dir="rtl" style="text-align:right">` |
| `options` | survey options, below. Options you leave out keep the template's value |
| `rtl_wrapper` | `true` (default) or `false`. With `false`, right-to-left text is not wrapped in a `<div dir="rtl">`, and Qualtrics takes the direction from the survey language. Real Hebrew exports exist both ways |

`options`: `title` (string), `back_button` (bool), `save_and_continue` (bool),
`progress_bar` (Qualtrics value, for example `"None"`, `"Text"`), `anonymize` (bool:
anonymize responses), `next_button` and `previous_button` (button labels),
`partial_data` (for example `"+1 week"`).

## embedded_data

A list of field names that the flow or the text uses, for example
`["pid", "Condition"]`. Every field must be declared here. The builder refuses
undeclared fields, which catches typos. A field filled from the survey link (a
participant-pool id) is declared here and set with `{"set": {"pid": null}}` at the
top of the flow.

## Text values

Wherever a text is expected (question text, choices, items, anchors, scale labels):

- a string: `"How old are you?"`. A newline becomes a line break.
- a list of strings: paragraphs, joined with an empty line.
- a variants object: `{"male": "...", "female": "..."}`, see below.

Text is plain by default. `&`, `<` and `>` are escaped. Add `"format": "html"` to a
question to pass its text through as HTML (for example `<b>`). Choices are always
plain.

**Piping** (anywhere in text, also in `set` values and redirect URLs):

| write | becomes | for |
|---|---|---|
| `{{answer:tag}}` | `${q://QIDn/ChoiceTextEntryValue}` | a text-entry answer |
| `{{choice:tag}}` | `${q://QIDn/ChoiceGroup/SelectedChoices}` | the chosen option(s) |
| `{{field:name}}` | `${e://Field/name}` | an embedded-data field |
| `{{loop:N}}` | `${lm://Field/N}` | field N of the current row, inside a loop block only |

The builder translates tags to the final QIDs, so piping survives renumbering.

**Placeholders**: anything missing from the source is written as `[[...]]`, for
example `[[TODO: study duration]]`. Write the placeholder in the survey's language
so the text does not mix scripts (`[[المدة]]`). The report lists every placeholder,
and `--strict` fails while any is left.

## variants (optional)

For texts that change with an answer: grammatical gender in Hebrew or Arabic,
formal and informal address, or a pronoun for another person.

```json
"variants": {"names": ["male", "female"], "default": "male", "field_prefix": "pg_"}
```

A text written as `{"male": "...", "female": "..."}` is compared word by word. Words
that differ become embedded-data tokens (`pg_001`, `pg_002`, ...). The same word pair
always gets the same token. The default variant's words are set at the top of the
flow, and a `{"set_variant": "female"}` element (usually inside a branch on the
address-form question) sets the other words. Rules:

- All variants of one text must have the same number of words. Only single words
  may differ. Otherwise the builder stops. Then either rephrase, or make one
  question per variant and show the right one with a branch.
- Every variant name must appear in every variants object.
- A text that is the same in all variants can be a plain string.

## blocks

```json
{"id": "consent", "label": "Consent", "items": [ item, {"page_break": true}, item ]}
```

`id`: letters and digits, used by the flow. `label`: block description in Qualtrics.
`items`: questions and page breaks, in order. A block is shown as one page unless it
has page breaks.

`"randomize_questions": true` shows the block's questions in a random order.
`"randomize_questions": {"show": n}` shows n of them, drawn at random (for example 10 of
12 items, one item per question). `{"fixed": [tags]}` keeps the listed questions in
place and shuffles the rest, and `{"layout": ["intro", "*", "*", "last"]}` gives the
display order with `"*"` for each shuffled question. A block with any of these has no
page breaks and no loop.

### Loop blocks (Loop & Merge)

A block with `loop` is shown once per row. Inside it, `{{loop:N}}` is field N of the
current row (for example a stimulus text or an image URL):

```json
{"id": "stim", "label": "Stimuli",
 "loop": {"rows": [["apple", "red"], ["pear", "green"]], "random_subset": 1},
 "items": [{"type": "single", "tag": "like", "text": "Do you like the {{loop:2}} {{loop:1}}?", "choices": ["Yes", "No"]}]}
```

Every row has the same number of fields, all strings, inserted as they are (HTML
allowed). Without `random_subset` every row is shown, in order. With
`"random_subset": n` the participant sees n rows drawn at random. To learn in the flow
which row was shown, use `{"question": "like", "displayed_in_row": 1}` in a branch.
Other conditions on looped questions are not supported (for example "selected in any
iteration"), and neither is display logic that depends on a looped question.

### Items

Every question has `type` and `tag`. The tag is the data export tag, which is the column
name in the data file. It must be unique. Short names in letters, digits and `_` (`belief_pre`)
are best. Spaces are allowed (real exports have tags like `Q1 RP1`), but such a tag cannot
be piped. `required: true` forces a response, `"required": "request"` asks once and then lets the
participant continue (Qualtrics' "request response"). The default is not required, as in
Qualtrics.
`note` adds a line to the report.

| type | Qualtrics | extra keys |
|---|---|---|
| `text` | DB/TB descriptive text | `text`, `format` |
| `short_text` | TE/SL one line | `validation` (optional): `{"number": {"min": 18, "max": 99, "decimals": 0}}` (each part optional), `{"email": true}` or `{"min_chars": 4}` |
| `essay` | TE/ESTB essay box | |
| `long_text` | TE/ML multi-line | |
| `single` | MC/SAVR | `choices`, `values` (optional: the number written to the data file for each choice), `layout`: `vertical` (default), `horizontal` (SAHR), `dropdown` (DL), `columns` (SACOL, with `columns`: number) |
| `multi` | MC/MAVR | `choices`, `values` (optional), `layout`: `vertical` (default), `horizontal` (MAHR), `columns` (MACOL, with `columns`: number) |
| `form` | TE/FORM | `fields`: one labelled text box per field |
| `browser_info` | Meta/Browser | none. Records browser, operating system and screen size; participants don't see it |
| `sliders` | Slider/HSLIDER | `items` (one slider per item; omit for one slider without a label), `anchors: [low, high]` (or `[]` for no anchor labels), `min`, `max` |
| `matrix` | Matrix/Likert single answer | `items` (rows), `scale` (column labels), `values` (optional exported value per scale point, for example `[0,1,2,3,4]`), `item_tags` (optional data column name per row, for example `["mood_happy", "mood_sad"]`) |
| `timer` | Timing/PageTimer | optional `min_seconds` (the Next button appears only after this many seconds) and `max_seconds` (the page moves on by itself). Put it in the block whose page it times |

A choice is a text, or `{"text": "Other (please specify)", "other_text": true}` for a
choice with a text box. In a `multi` question, `{"text": "None of these", "exclusive": true}`
makes a choice that clears all others when selected.

**Choice codes.** Qualtrics writes a code for each choice to the data file. By default
the codes are 1, 2, 3 ... in display order. To keep other codes, which an edited survey
often has, give every choice an id: `{"text": "No", "id": 2}`. Either all choices of a
question have an id or none has. The same works for matrix `items` and `scale` entries.
`"choice"` in a condition always means this code.

**Options on any question:**

| key | for | meaning |
|---|---|---|
| `randomize_choices: true` | `single`, `multi`, `matrix` (rows) | show the choices in a new random order for each participant |
| `randomize_choices: {"fixed": [codes]}` | same | the listed choices stay where they are (for example "Other" last), the rest are shuffled |
| `randomize_choices: {"layout": [code or "*", ...]}` | same | the display order: each `"*"` is a place for one of the unlisted choices, drawn at random |
| `show_if: condition` | every type except `timer` | display logic: show the question only if the condition holds. Same conditions as in the flow. The condition may only use questions that come earlier in the spec and are on an earlier page. Logic on the same page is not supported |

A random subset of choices or matrix rows is not supported (no real export shows its
structure). For "10 of 12 items", make each item a question in a block with
`"randomize_questions": {"show": 10}`.

`randomize_choices: true` moves every choice, including "Other" or "Prefer not to say".
Use `{"fixed": [...]}` to keep those in place.

Every type needs a question of the same Qualtrics type in the template. A `layout`
needs its own selector in the template too. The builder tells you what is missing.

## flow

A list of elements, run top to bottom. Each element has exactly one of these keys:

| element | meaning |
|---|---|
| `{"block": "id"}` | show a block |
| `{"set": {"field": "value", "other": null}}` | embedded data. `null` declares without a value (for example a field read from the survey link) |
| `{"set_variant": "female"}` | set every variant token to that variant's words |
| `{"if": condition, "then": [...], "description": "..."}` | branch |
| `{"randomize": [...], "subset": 1, "even": true}` | randomizer: shows `subset` of the listed elements. `subset` equal to the count shows all of them in random order |
| `{"group": [...], "description": "..."}` | a group of elements, for example to randomize several blocks as one unit |
| `{"end": "default"}` | end of survey with the default message |
| `{"end": {"redirect": "https://..."}}` | end of survey with a redirect (participant-pool completion link) |

A condition is one of:

- `{"question": "tag", "choice": 2}`: choice 2 (counted from 1) of a single or multi
  question is selected. `"choice"` may also be the exact choice text (default variant).
  Add `"op": "not_selected"` for the opposite.
- `{"field": "Condition", "equals": "A"}`: an embedded field equals a value
  (`"not_equals"` for the opposite).
- `{"device": "mobile"}`: the participant uses a phone (often used to end the survey on phones).
- `{"question": "tag", "displayed_in_row": N}`: a question in a loop block was shown in loop
  row N (branches only).
- `{"any": [cond, cond, ...]}` or `{"all": [...]}`: joined with Or or And. Nesting is
  not supported.

Two conditions of a design are usually a randomizer that sets a field, followed by
one branch per condition:

```json
{"randomize": [{"set": {"Condition": "A"}}, {"set": {"Condition": "B"}}], "subset": 1, "even": true},
{"if": {"field": "Condition", "equals": "A"}, "then": [{"block": "writeA"}]},
{"if": {"field": "Condition", "equals": "B"}, "then": [{"block": "writeB"}]}
```

This keeps the condition in the data as a field.

## Not supported (on purpose, for now)

Two things cannot be carried by any `.qsf`, ours or Qualtrics' own: a custom
end-of-survey message and the error message of a custom validation. Both are stored in
the account's message library, and the survey file only points to them by id. Put a
closing text in a last block and use `{"end": "default"}` instead, or set the message
again in Qualtrics after import.

Display logic on the same page, skip logic, random subsets inside advanced
randomization, validation other than forced or requested response, number, email and minimum
characters (for example "at least N choices" or custom logic), quotas, JavaScript,
custom end-of-survey messages, scoring, translations into several languages in one file,
nested and/or groups, per-question display settings such as label position, loops whose
rows come from an earlier answer, conditions on "any iteration" of a loop, and question
types not in the table. Add them only after a real export shows their structure.
