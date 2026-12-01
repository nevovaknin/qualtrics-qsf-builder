# Build report: מחקר לדוגמה (סינתטי, עברית)

- Spec: `examples/gender_he/spec.json`
- Output: `examples/gender_he/survey.qsf`
- Templates: `templates/template.qsf`

## Summary

- Language HE, direction rtl
- 12 questions in 8 blocks, 19 flow elements
- Embedded data fields: id, Condition
- Variant tokens: 9 (variants ['male', 'female'], default male)

## Question types and the template payload each was copied from

| Qualtrics type | template file | template QID | keys removed from the copy |
|---|---|---|---|
| DB/TB | `template.qsf` | QID1 | - |
| MC/SAVR/TX | `template.qsf` | QID7 | - |
| Matrix/Likert/SingleAnswer | `template.qsf` | QID8 | - |
| TE/ESTB | `template.qsf` | QID11 | - |
| TE/SL | `template.qsf` | QID14 | - |
| Timing/PageTimer | `template.qsf` | QID15 | - |

## Placeholders still open

- [[משך המחקר בדקות]]
- [[הסבר על מטרת המחקר]]
- [[קישור הזיכוי בסונה]]

## Notes

- Synthetic example. The Hebrew text was written to show gendered address forms and is not a validated instrument.
- Text before the address-form question uses slash forms, because the form is not known yet.
- Rows of the mood questions differ by gender, so they get item_tags; otherwise the data file would show token codes as column names.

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
