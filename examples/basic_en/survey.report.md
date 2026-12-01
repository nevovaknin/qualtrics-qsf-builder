# Build report: Example study (synthetic, English)

- Spec: `examples/basic_en/spec.json`
- Output: `examples/basic_en/survey.qsf`
- Templates: `templates/template.qsf`

## Summary

- Language EN, direction ltr
- 15 questions in 9 blocks, 24 flow elements
- Embedded data fields: pid, Condition
- Variant tokens: 1 (variants ['neutral', 'man', 'woman'], default neutral)

## Question types and the template payload each was copied from

| Qualtrics type | template file | template QID | keys removed from the copy |
|---|---|---|---|
| DB/TB | `template.qsf` | QID1 | - |
| MC/MAVR/TX | `template.qsf` | QID4 | - |
| MC/SAVR/TX | `template.qsf` | QID7 | - |
| Matrix/Likert/SingleAnswer | `template.qsf` | QID8 | - |
| Slider/HSLIDER | `template.qsf` | QID10 | - |
| TE/ESTB | `template.qsf` | QID11 | - |
| TE/SL | `template.qsf` | QID14 | - |
| Timing/PageTimer | `template.qsf` | QID15 | - |

## Placeholders still open

- [[TODO: duration]]
- [[TODO: contact details]]
- [[TODO: participant-pool completion URL]]

## Notes

- Synthetic example. All text is invented to exercise the builder; it is not a validated instrument.
- Text variants: the person the participant thinks about is referred to as 'them' until the participant says whether this person is a man or a woman.

## Self-checks (scripts/check_qsf.py)

Result: 0 error(s), 3 warning(s), 0 note(s)


## Checked by script

- The file is valid JSON with the template's top-level structure and element kinds.
- Every question is in exactly one block, every block is in the flow, every flow reference exists.
- Question IDs, data export tags, block IDs and flow IDs are unique.
- Every embedded-data field used in text or in a branch is defined in the flow.
- Every piped answer refers to an existing question shown earlier.
- Branch conditions point to existing questions and choices; multi-condition branches use Qualtrics' 'Conjuction' key.

## Only a person can verify (import and preview in Qualtrics)

1. Import the .qsf (Survey > Import from a QSF file). The import itself is the first test.
2. Preview every path: each condition of each randomizer, each variant (for example each address form), each exit.
3. Check that piped text and variant words appear correctly in context.
4. Check text direction, line breaks and bold text on a phone and a desktop.
5. Check forced responses and validation messages.
6. Fill in the placeholders above and test the end-of-survey redirect with a test participant.
7. Export a few preview responses and check the column names and recoded values.
