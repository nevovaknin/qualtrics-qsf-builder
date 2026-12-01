#!/usr/bin/env python3
"""Turn a Qualtrics export into a clean, shareable template survey.

Usage:
    python3 strip_template.py export.qsf [more.qsf ...] --out template.qsf

Keeps one question per (QuestionType, Selector, SubSelector), replaces every
participant-facing text with a neutral English label, removes logic and
JavaScript, and replaces survey, owner and brand identifiers with neutral values.
The result is itself a small survey (one block, one flow element) so it can be
imported into Qualtrics to confirm it.

At the end it lists every distinct string left in the file. Read that list:
the script removes text it knows about, but only a person can confirm that
nothing study-specific is left.
"""
import argparse
import copy
import json
import os
import re
import sys

NEUTRAL_SURVEY_ID = "SV_TemplateSurvey1"
NEUTRAL_USER_ID = "UR_TemplateOwner01"
NEUTRAL_RS_ID = "RS_TemplateRespSt1"
NEUTRAL_DATE = "2000-01-01 00:00:00"
# Verified by import (2026-12): Qualtrics refuses a file whose SurveyBrandID is empty, but
# accepts any brand name, also a made-up one, with this dynamic ("templated") theme. The
# built-in "MQ" skins import too but are static themes, unsupported from January 2027.
NEUTRAL_BRAND = "qsftemplate"
NEUTRAL_SKIN = {"brandingId": None, "templateId": "*base", "overrides": None}

# Keys that carry study logic or code. Builders must never inherit them.
LOGIC_KEYS = ("DisplayLogic", "SkipLogic", "InPageDisplayLogic", "QuestionJS", "Randomization",
              "DynamicChoices", "DynamicChoicesData", "VariableNaming", "AnalyzeChoices",
              "RecodeValues", "ScoringCategories", "DataVisibility_Unsafe", "SearchSource_Unsafe")

# Survey-option keys that hold text or identify an account.
SO_TEXT_KEYS = ("Header", "Footer", "headerMid", "footerMid", "EOSMessage", "EOSMessageLibrary",
                "InactiveMessage", "InactiveMessageLibrary", "SurveyLinkCompletedMessage",
                "SurveyLinkCompletedMessageLibrary", "SurveyMetaDescription", "NextButton",
                "PreviousButton", "nextButtonMid", "previousButtonMid", "libraryId", "Password")


def key_of(p):
    return (p.get("QuestionType"), p.get("Selector"), p.get("SubSelector"))


def label_of(k):
    return "/".join(x for x in k if x)


def neutral_question(p, n, k):
    """Return a copy of payload p with neutral text, choices and identifiers."""
    q = copy.deepcopy(p)
    removed = [key for key in LOGIC_KEYS if q.pop(key, None) is not None]
    qid = "QID%d" % n
    tag = "tpl_" + re.sub(r"[^A-Za-z0-9]+", "_", label_of(k)).lower()
    q["QuestionID"], q["DataExportTag"], q["QuestionDescription"] = qid, tag, tag
    text = "Template question (%s)" % label_of(k)
    if q.get("QuestionType") == "Timing":
        text = "Timing"
    elif q.get("QuestionType") == "Meta":
        text = "Browser Meta Info"        # Qualtrics' own default text for this question
    q["QuestionText"] = text
    if "QuestionText_Unsafe" in q:
        q["QuestionText_Unsafe"] = text
    if isinstance(q.get("DefaultChoices"), (dict, list)):
        q["DefaultChoices"] = False
    if q.get("ChoiceDataExportTags"):
        q["ChoiceDataExportTags"] = False
    # Choices: keep the ids and per-choice flags (such as TextEntry), neutralize the text.
    # Timing choices are Qualtrics' own fixed labels and are kept.
    # Timing and Meta (browser info) choices are Qualtrics' own fixed labels. They are kept:
    # verified by import (2026-12), a browser info question with renamed labels is refused.
    if isinstance(q.get("Choices"), dict) and q.get("QuestionType") not in ("Timing", "Meta"):
        new = {}
        for i, cid in enumerate(q.get("ChoiceOrder") or list(q["Choices"]), 1):
            cid = str(cid)
            c = copy.deepcopy(q["Choices"].get(cid, {}))
            c["Display"] = "Choice %d" % i
            for extra in ("Image", "ImageDescription", "DisplayLogic", "Variable"):
                c.pop(extra, None)
            new[cid] = c
        q["Choices"] = new
    if q.get("QuestionType") != "Matrix":
        # Only matrices use Answers. Some exports carry leftovers on other types (a slider
        # with 11 answer points); sliders without them import fine.
        for k in ("Answers", "AnswerOrder"):
            q.pop(k, None)
    if isinstance(q.get("Answers"), dict):
        order = q.get("AnswerOrder") or list(q["Answers"])
        q["Answers"] = {str(a): {"Display": "Scale point %d" % i} for i, a in enumerate(order, 1)}
    if isinstance(q.get("Labels"), dict):
        q["Labels"] = {lk: {"Display": "Anchor %s" % lk} for lk in q["Labels"]}
    v = q.get("Validation") or {}
    if isinstance(v.get("Settings"), dict):
        for msgkey in ("CustomValidation", "ValidationMessage"):
            v["Settings"].pop(msgkey, None)
    q["Language"] = []          # translations would carry study text
    return q, removed


def supported_keys():
    """(QuestionType, Selector, SubSelector) of every question type build_qsf.py can build."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from qsfkit.common import LAYOUTS, TYPES
    return set(TYPES.values()) | {(TYPES[t][0],) + v for (t, _), v in LAYOUTS.items()}


def strip(exports, only=None):
    base = copy.deepcopy(exports[0])
    picked, sources, removed_all = {}, {}, {}
    for name, d in enumerate(exports):
        for e in d.get("SurveyElements", []):
            if e.get("Element") != "SQ":
                continue
            k = key_of(e["Payload"])
            if only is not None and k not in only:
                continue
            if k not in picked:
                picked[k] = e["Payload"]
                sources[k] = (name, e["Payload"].get("QuestionID"))

    questions = []
    for n, k in enumerate(sorted(picked, key=lambda k: tuple(x or "" for x in k)), 1):
        q, removed = neutral_question(picked[k], n, k)
        questions.append(q)
        removed_all[label_of(k)] = removed

    entry = base["SurveyEntry"]
    entry.update({"SurveyID": NEUTRAL_SURVEY_ID, "SurveyName": "Template survey", "SurveyDescription": None,
                  "SurveyOwnerID": NEUTRAL_USER_ID, "CreatorID": NEUTRAL_USER_ID, "SurveyBrandID": NEUTRAL_BRAND,
                  "DivisionID": None, "SurveyLanguage": "EN", "SurveyActiveResponseSet": NEUTRAL_RS_ID,
                  "SurveyStatus": "Inactive", "SurveyCreationDate": NEUTRAL_DATE, "LastModified": NEUTRAL_DATE,
                  "LastAccessed": "0000-00-00 00:00:00", "LastActivated": "0000-00-00 00:00:00"})

    keep = {"BL", "FL", "SO", "QC", "RS", "PROJ", "SCO", "STAT", "PL"}
    out_els, dropped = [], set()
    for e in base["SurveyElements"]:
        k = e.get("Element")
        if k == "SQ":
            continue
        if k not in keep:
            dropped.add(k)
            continue
        e = copy.deepcopy(e)
        p = e.get("Payload")
        if k == "BL":
            blocks = list(p.values()) if isinstance(p, dict) else list(p)
            std = copy.deepcopy(next(b for b in blocks if b.get("Type") in ("Standard", "Default")))
            trash = copy.deepcopy(next((b for b in blocks if b.get("Type") == "Trash"),
                                       {"Type": "Trash", "Description": "Trash / Unused Questions",
                                        "ID": "BL_trash000000001"}))
            trash["BlockElements"] = []
            std.update({"Type": "Standard", "SubType": "", "Description": "Template questions",
                        "ID": "BL_templateQs00001"})
            # Some exports have blocks without Options; the template must be importable on
            # its own, so give the block the settings every imported survey here had.
            if not isinstance(std.get("Options"), dict):
                std["Options"] = {"BlockLocking": "false", "RandomizeQuestions": "false", "BlockVisibility": "Expanded"}
            for lk in ("Looping", "LoopingOptions", "Randomization"):
                std["Options"].pop(lk, None)
            std["Options"]["RandomizeQuestions"] = "false"
            std["BlockElements"] = [{"Type": "Question", "QuestionID": q["QuestionID"]} for q in questions]
            e["Payload"] = {"1": trash, "2": std}
        elif k == "FL":
            e["Payload"] = {"Type": "Root", "FlowID": "FL_1", "Properties": {"Count": 3},
                            "Flow": [{"Type": "Standard", "ID": "BL_templateQs00001", "FlowID": "FL_2", "Autofill": []}]}
        elif k == "SO":
            for sk in SO_TEXT_KEYS:
                if sk in p:
                    p[sk] = "" if isinstance(p[sk], str) or p[sk] is None else p[sk]
            p.update({"SurveyTitle": "Template survey", "SurveyName": "Template survey",
                      "AvailableLanguages": {"EN": []}, "EOSRedirectURL": "https://",
                      "SkinLibrary": "", "SkinType": "templated", "Skin": dict(NEUTRAL_SKIN)})
            p.pop("CustomStyles", None)          # the source survey's own CSS, not part of a neutral template
            p.pop("ActiveResponseSet", None)
            p["ActiveResponseSet"] = None
        elif k == "QC":
            e["SecondaryAttribute"] = str(len(questions))
        elif k == "RS":
            e["PrimaryAttribute"] = NEUTRAL_RS_ID
        elif k == "PL" and isinstance(p, dict):
            p["PreviewID"] = "00000000-0000-0000-0000-000000000000"
        e["SurveyID"] = NEUTRAL_SURVEY_ID
        out_els.append(e)
    for q in questions:
        out_els.append({"SurveyID": NEUTRAL_SURVEY_ID, "Element": "SQ", "PrimaryAttribute": q["QuestionID"],
                        "SecondaryAttribute": q["DataExportTag"], "TertiaryAttribute": None, "Payload": q})
    base["SurveyElements"] = out_els
    return base, sources, removed_all, sorted(dropped)


def all_strings(obj, acc):
    if isinstance(obj, str):
        acc.add(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            all_strings(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            all_strings(v, acc)
    return acc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("exports", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--supported-only", action="store_true",
                    help="keep only the question types build_qsf.py can build")
    a = ap.parse_args(argv)
    exports = []
    for f in a.exports:
        with open(f, encoding="utf-8") as fh:
            exports.append(json.load(fh))
    out, sources, removed, dropped = strip(exports, supported_keys() if a.supported_only else None)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("wrote %s with %d question types:" % (a.out, len(sources)))
    for k, (fi, qid) in sorted(sources.items(), key=lambda kv: label_of(kv[0])):
        print("  %-28s from %s %s; removed keys: %s" % (label_of(k), a.exports[fi], qid, removed[label_of(k)] or "-"))
    if dropped:
        print("dropped element kinds (notes, triggers, actions): %s" % dropped)
    strings = sorted(all_strings(out, set()))
    non_ascii = [s for s in strings if any(ord(c) > 127 for c in s)]
    print("\nReview these %d distinct strings; nothing study-specific may remain:" % len(strings))
    for s in strings:
        print("  %r" % s[:120])
    if non_ascii:
        print("\nerror: %d string(s) contain non-ASCII text; remove them by hand." % len(non_ascii))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
