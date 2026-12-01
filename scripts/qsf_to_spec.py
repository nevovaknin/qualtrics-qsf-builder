#!/usr/bin/env python3
"""Convert an existing Qualtrics survey file (.qsf) into a survey spec.

Usage:
    python3 qsf_to_spec.py survey.qsf --out spec.json
                           [--variant-prefix pg_ --variant-names male female]

Use it to edit an existing survey through a spec, or to check that a survey can be
rebuilt. Only what build_qsf.py can build is converted; anything else (display
logic, JavaScript, loops, question types without a spec type) stops the
conversion with a message, or is listed in the spec's "notes" when it is safe to
drop.

Variant tokens: if the survey sets word tokens in embedded data (for example
pg_001, pg_002 ... with default values at the top of the flow and other values in
a branch), give their common prefix and a name for each variant (default first).
Texts that use the tokens become variant objects again.
"""
import argparse
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_qsf  # noqa: E402
from build_qsf import TYPES, LAYOUTS  # noqa: E402

KEY_TO_TYPE = {v: k for k, v in TYPES.items()}
for (t, layout), (sel, sub) in LAYOUTS.items():
    KEY_TO_TYPE.setdefault((TYPES[t][0], sel, sub), t)
SEL_TO_LAYOUT = {(t, sel): layout for (t, layout), (sel, sub) in LAYOUTS.items()}

RTL_WRAP = re.compile(r'^<div dir="rtl" style="text-align:right">(.*)</div>$', re.S)
FIELD_RE = re.compile(r"\$\{e://Field/([^}]+)\}")
QREF_RE = re.compile(r"\$\{q://(QID\d+)/(ChoiceTextEntryValue|ChoiceGroup/SelectedChoices)\}")
OPT_BACK = {"SurveyTitle": "title", "BackButton": "back_button", "SaveAndContinue": "save_and_continue",
            "ProgressBarDisplay": "progress_bar", "AnonymizeResponse": "anonymize",
            "NextButton": "next_button", "PreviousButton": "previous_button", "PartialData": "partial_data"}


class ConvertError(Exception):
    pass


def as_list(x):
    """Some real exports write a list as an object with numeric keys ({"0": a, "29": b}),
    left over from deleted items. Read both forms as a list in key order."""
    if isinstance(x, dict):
        return [x[k] for k in sorted(x, key=lambda k: int(k))]
    return list(x or [])


def unexpected(e):
    """Message for a problem found while collecting: our own errors as they are, anything
    else as an unexpected structure (the file differs from every export seen so far)."""
    return str(e) if isinstance(e, ConvertError) else "unexpected structure (%s: %s)" % (type(e).__name__, e)


class Converter:
    def __init__(self, qsf, prefix=None, names=None, drop_js=False, collect=False):
        """collect=True: record every problem in self.problems and keep going (used by
        profile_qsf.py) instead of stopping at the first one."""
        self.qsf, self.prefix, self.names, self.drop_js = qsf, prefix, names, drop_js
        self.collect = collect
        self.problems = []       # (where, message)
        self.notes = []
        els = qsf["SurveyElements"]
        self.payloads = {e["Payload"]["QuestionID"]: e["Payload"] for e in els if e["Element"] == "SQ"}
        # Data export tags become spec tags. Qualtrics tolerates duplicates; the spec does
        # not (they make ambiguous data columns), so a repeated tag gets a suffix.
        self.tag, seen = {}, set()
        for q, p in self.payloads.items():
            tag, n = p["DataExportTag"], 1
            while tag in seen:
                n += 1
                tag = "%s_%d" % (p["DataExportTag"], n)
            if tag != p["DataExportTag"]:
                self.notes.append("data export tag %r of %s was used twice; renamed to %r" % (p["DataExportTag"], q, tag))
            seen.add(tag)
            self.tag[q] = tag
        self.root = next(e for e in els if e["Element"] == "FL")["Payload"]
        self.so = next(e for e in els if e["Element"] == "SO")["Payload"]
        bl = next(e for e in els if e["Element"] == "BL")["Payload"]
        self.blocks = list(bl.values()) if isinstance(bl, dict) else list(bl)
        self.rtl = False
        self.unwrapped = 0       # question texts without the rtl wrapper
        self.token_values = {}   # field -> [value per variant]
        self.token_sets = []     # FlowIDs of embedded-data elements that only set tokens
        if prefix:
            self.find_tokens()

    # -- variant tokens -------------------------------------------------------
    def is_token(self, field):
        return bool(self.prefix) and field.startswith(self.prefix)

    def find_tokens(self):
        if not self.names or len(self.names) < 2:
            raise ConvertError("--variant-prefix needs --variant-names (default first)")
        sets = []
        def walk(n):
            if n.get("Type") == "EmbeddedData":
                fs = [f for f in n["EmbeddedData"] if self.is_token(f["Field"])]
                if fs:
                    sets.append((n, {f["Field"]: f.get("Value", "") for f in fs}))
            for c in n.get("Flow") or []:
                walk(c)
        walk(self.root)
        if not sets:
            raise ConvertError("no embedded data field starts with %r" % self.prefix)
        default = sets[0][1]
        for f, v in default.items():
            self.token_values[f] = [v] + [None] * (len(self.names) - 1)
        others = sets[1:]
        if len(others) != len(self.names) - 1:
            raise ConvertError("found %d alternative token sets, expected %d (one per non-default variant)"
                               % (len(others), len(self.names) - 1))
        for i, (node, vals) in enumerate(others, 1):
            if set(vals) != set(default) or len(node["EmbeddedData"]) != len(vals):
                raise ConvertError("flow element %s sets other fields together with the tokens" % node["FlowID"])
            for f, v in vals.items():
                self.token_values[f][i] = v
            self.token_sets.append((node["FlowID"], self.names[i]))

    # -- text -----------------------------------------------------------------
    def pipes(self, s):
        def q(m):
            kind = "answer" if m.group(2) == "ChoiceTextEntryValue" else "choice"
            return "{{%s:%s}}" % (kind, self.tag[m.group(1)])
        s = QREF_RE.sub(q, s)
        s = re.sub(r"\$\{lm://Field/(\d+)\}", r"{{loop:\1}}", s)
        return FIELD_RE.sub(lambda m: m.group(0) if self.is_token(m.group(1)) else "{{field:%s}}" % m.group(1), s)

    def text(self, s, wrap=False):
        """Return (spec text value, format)."""
        s = s or ""
        if wrap:
            m = RTL_WRAP.match(s)
            if m:
                self.rtl = True
                s = m.group(1)
            else:
                self.unwrapped += 1
        fmt = "html" if re.search(r"<(?!br\s*/?>)[a-zA-Z/]", s) else "text"
        if fmt == "text":
            plain = html.unescape(re.sub(r"<br\s*/?>", "\n", s))
            # Plain text only if the builder would turn it back into exactly the same HTML
            # (otherwise entities like &nbsp; or <br /> would be lost).
            if html.escape(plain, quote=False).replace("\n", "<br>") == s:
                s = plain
            else:
                fmt = "html"
        s = self.pipes(s)
        fields = [f for f in FIELD_RE.findall(s) if self.is_token(f)]
        if not fields:
            return s, fmt
        out = {}
        for i, name in enumerate(self.names):
            out[name] = FIELD_RE.sub(lambda m: self.token_values[m.group(1)][i] if self.is_token(m.group(1)) else m.group(0), s)
        return out, fmt

    # -- questions ------------------------------------------------------------
    def question(self, p):
        key = (p["QuestionType"], p["Selector"], p.get("SubSelector"))
        t = KEY_TO_TYPE.get(key)
        where = "%s (%s)" % (p["QuestionID"], p["DataExportTag"])
        if t is None:
            raise ConvertError("%s: no spec type for %s" % (where, "/".join(x for x in key if x)))
        if p.get("QuestionJS") and self.drop_js:
            self.notes.append("JavaScript removed from %s; add it again in Qualtrics if it is needed" % p["DataExportTag"])
        elif p.get("QuestionJS"):
            raise ConvertError("%s has QuestionJS, which the spec cannot express (use --drop-javascript to "
                               "convert without it)" % where)
        for bad in ("SkipLogic", "InPageDisplayLogic"):
            if p.get(bad):
                raise ConvertError("%s has %s, which the spec cannot express" % (where, bad))
        self.audit(p, t, where)
        it = {"type": t, "tag": self.tag[p["QuestionID"]]}
        if p["Selector"] != TYPES[t][1]:
            it["layout"] = SEL_TO_LAYOUT[(t, p["Selector"])]
            if it["layout"] == "columns":
                it["columns"] = (p.get("Configuration") or {}).get("NumColumns")
        rnd = p.get("Randomization")
        if rnd and rnd.get("Type") not in (None, "None"):
            if rnd.get("Type") == "Advanced":
                if rnd.get("EvenPresentation") or rnd.get("TotalRandSubset") not in ("", None):
                    raise ConvertError("%s uses advanced choice randomization with even presentation or a "
                                       "subset, which the spec cannot express" % where)
                it["randomize_choices"] = self.advanced_layout(
                    rnd.get("Advanced") or {}, [str(c) for c in (p.get("ChoiceOrder") or list(p.get("Choices") or {}))],
                    where, name=int)
            elif rnd.get("Type") != "All" or rnd.get("Advanced") or rnd.get("TotalRandSubset") not in ("", None):
                raise ConvertError("%s uses a choice randomization the spec cannot express (%s)" % (where, rnd.get("Type")))
            else:
                it["randomize_choices"] = True
        if t not in ("timer", "browser_info"):
            txt, fmt = self.text(p.get("QuestionText"), wrap=True)
            it["text"] = txt
            if fmt == "html":
                it["format"] = "html"
        settings = (p.get("Validation") or {}).get("Settings") or {}
        if t not in ("text", "timer", "browser_info"):
            fr = settings.get("ForceResponse")
            it["required"] = True if fr == "ON" else ("request" if fr == "RequestResponse" else False)
        if t == "short_text" and settings.get("Type") == "ContentType" and settings.get("ContentType") == "ValidNumber":
            vn = settings.get("ValidNumber") or {}
            num = {}
            for k, q in (("min", "Min"), ("max", "Max"), ("decimals", "NumDecimals")):
                if vn.get(q) not in (None, ""):
                    num[k] = float(vn[q]) if "." in str(vn[q]) else int(vn[q])
            it["validation"] = {"number": num}
        elif t == "short_text" and settings.get("Type") == "ContentType" and settings.get("ContentType") == "ValidEmail":
            it["validation"] = {"email": True}
        elif t == "short_text" and settings.get("Type") == "MinChar":
            it["validation"] = {"min_chars": int(settings.get("MinChars"))}
        def choice_list(ch, order, allow_other):
            missing = [c for c in order if str(c) not in ch]
            if missing:
                # Seen in real exports: an order entry for a deleted choice. Qualtrics ignores it.
                self.notes.append("%s: choice order lists %s, which do not exist; ignored" % (where, missing))
                order = [c for c in order if str(c) in ch]
            # Ids are the codes in the data file. Keep them when they are not simply 1..n.
            keep_ids = [str(c) for c in order] != [str(i) for i in range(1, len(order) + 1)]
            out = []
            for cid in order:
                c = ch[str(cid)]
                txt, _ = self.text(c.get("Display"))
                other = allow_other and c.get("TextEntry") in ("true", True)
                excl = c.get("ExclusiveAnswer") is True
                if keep_ids or other or excl:
                    o = {"text": txt}
                    if other:
                        o["other_text"] = True
                    if excl:
                        o["exclusive"] = True
                    if keep_ids:
                        o["id"] = int(cid)
                    out.append(o)
                else:
                    out.append(txt)
            return out
        if t in ("single", "multi"):
            it["choices"] = choice_list(p["Choices"], p.get("ChoiceOrder") or list(p["Choices"]), True)
            rv = p.get("RecodeValues")
            if rv:
                order = [str(c) for c in (p.get("ChoiceOrder") or list(p["Choices"])) if str(c) in p["Choices"]]
                try:
                    it["values"] = [int(rv[c]) for c in order]
                except (KeyError, ValueError):
                    raise ConvertError("%s has recoded values that are not one whole number per choice" % where)
        if t == "form":
            it["fields"] = choice_list(p["Choices"], p.get("ChoiceOrder") or list(p["Choices"]), False)
        if t == "sliders":
            items = choice_list(p["Choices"], p.get("ChoiceOrder") or list(p["Choices"]), False)
            if items != [""]:
                it["items"] = items
            lab = p.get("Labels") or {}
            if not lab:
                it["anchors"] = []
            else:
                it["anchors"] = [self.text(lab.get("1", {}).get("Display"))[0], self.text(lab.get("2", {}).get("Display"))[0]]
            conf = p.get("Configuration") or {}
            it["min"], it["max"] = conf.get("CSSliderMin", 0), conf.get("CSSliderMax", 100)
        if t == "matrix":
            it["items"] = choice_list(p["Choices"], p.get("ChoiceOrder") or list(p["Choices"]), False)
            order = [str(a) for a in (p.get("AnswerOrder") or list(p["Answers"]))]
            it["scale"] = choice_list(p["Answers"], order, False)
            cdet = p.get("ChoiceDataExportTags")
            if cdet:
                it["item_tags"] = [cdet.get(str(c), "") for c in (p.get("ChoiceOrder") or list(p["Choices"]))]
            rv = p.get("RecodeValues")
            if rv:
                it["values"] = [float(rv[a]) if "." in str(rv[a]) else int(rv[a]) for a in order]
        if t == "timer":
            conf = p.get("Configuration") or {}
            for k, q in (("min_seconds", "MinSeconds"), ("max_seconds", "MaxSeconds")):
                if str(conf.get(q) or 0) != "0":
                    it[k] = int(conf[q])
            if conf.get("ShowTimer") or conf.get("Seconds"):
                raise ConvertError("%s is a visible countdown timer, which the spec cannot express" % where)
        if p.get("ChoiceDataExportTags") and t != "matrix":
            raise ConvertError("%s has custom column names on a %s question, which the spec cannot express" % (where, t))
        if p.get("DisplayLogic"):
            dl = p["DisplayLogic"]
            if dl.get("inPage"):
                raise ConvertError("%s has display logic on the same page, which the spec cannot express" % where)
            it["show_if"] = self.logic(dl, where)
        return it

    @staticmethod
    def advanced_layout(adv, order, where, name=str):
        """Read Qualtrics' advanced randomization as a spec layout: {"fixed": [...]} when the
        named items stay in their own places, else {"layout": [... "*" ...]}. Subsets and
        hidden items stop the conversion."""
        fo, ra = [str(x) for x in as_list(adv.get("FixedOrder"))], [str(x) for x in as_list(adv.get("RandomizeAll"))]
        if as_list(adv.get("RandomSubSet")) or as_list(adv.get("Undisplayed")) or str(adv.get("TotalRandSubset") or 0) != "0":
            raise ConvertError("%s uses advanced randomization with subsets or hidden items, which the spec cannot express" % where)
        named = [x for x in fo if x != "{~Randomized~}"]
        if (sorted(named + ra) != sorted(order) or len(set(named)) != len(named)
                or fo.count("{~Randomized~}") != len(ra) or len(fo) != len(order)):
            raise ConvertError("%s uses an advanced randomization layout the spec cannot express" % where)
        layout = ["*" if x == "{~Randomized~}" else x for x in fo]
        # "fixed" needs at least one fixed item; all-shuffled stays a layout of "*".
        if named and ra and layout == [x if x in named else "*" for x in order]:
            return {"fixed": [name(x) for x in order if x in named]}
        return {"layout": ["*" if x == "*" else name(x) for x in layout]}

    def audit(self, p, t, where):
        """Stop on anything the spec would silently lose."""
        issues = []
        st = (p.get("Validation") or {}).get("Settings") or {}
        known = {"ForceResponse", "ForceResponseType", "Type"}
        if st.get("Type") == "ContentType" and st.get("ContentType") in ("ValidNumber", "ValidEmail") and t == "short_text":
            known |= {"ContentType", "ValidNumber", "ValidDateType", "ValidPhoneType", "ValidZipType"}
            # Only one validation type is active. Character limits next to a content type
            # (seen in real exports) are leftovers of a type switched off; dropped with a note.
            left = [k for k in ("MinChars", "TotalChars") if st.get(k) not in (None, "")]
            if left:
                self.notes.append("%s: inactive %s next to %s validation dropped"
                                  % (self.tag[p["QuestionID"]], "/".join(left), st.get("ContentType")))
                known |= set(left)
        elif st.get("Type") == "MinChar" and t == "short_text":
            known |= {"MinChars"}
        elif st.get("Type") == "CustomValidation":
            # Its error message lives in the account's message library, not in the file.
            issues.append("custom validation (its error message is in the account's message library, "
                          "not in the .qsf; set it again in Qualtrics)")
            known |= {"CustomValidation", "MinChoices", "MinChars"}
        elif st.get("Type") not in (None, "None"):
            issues.append("validation type %r" % (st.get("ContentType") or st.get("Type")))
        if st.get("Type") in (None, "None") and "MinChoices" in st and t == "multi":
            # Seen in real exports next to Type "None": a leftover of a switched-off
            # validation, not an active one. Dropped, with a note.
            self.notes.append("%s: inactive MinChoices setting (validation type None) dropped" % self.tag[p["QuestionID"]])
            known = known | {"MinChoices"}
        extra = sorted(k for k, v in st.items() if k not in known and v not in (None, "", "OFF", False))
        if extra:
            issues.append("validation settings %s" % extra)
        if p.get("RecodeValues") and t not in ("matrix", "single", "multi"):
            issues.append("recoded values on a %s question" % t)
        if p.get("VariableNaming") and t in ("single", "multi"):
            self.notes.append("%s: value labels (VariableNaming) dropped" % self.tag[p["QuestionID"]])
        if isinstance(p.get("DefaultChoices"), (dict, list)) and p["DefaultChoices"]:
            issues.append("default answers")
        for c in (p.get("Choices") or {}).values():
            if not isinstance(c, dict):
                continue
            for k in ("DisplayLogic", "Image"):
                if c.get(k):
                    issues.append("a choice with %s" % k)
            if c.get("ExclusiveAnswer") and t != "multi":
                issues.append("an exclusive choice on a %s question" % t)
        if issues:
            raise ConvertError("%s uses %s, which the spec cannot express" % (where, ", ".join(sorted(set(issues)))))

    def block(self, b, n):
        opts = b.get("Options") or {}
        loop = None
        if opts.get("Looping") == "Static":
            lo = opts.get("LoopingOptions") or {}
            st = lo.get("Static") or {}
            rows = [[st[r][f] for f in sorted(st[r], key=int)] for r in sorted(st, key=int)]
            if lo.get("Randomization") == "Subset":
                loop = {"rows": rows, "random_subset": int(lo.get("TotalRandSubset"))}
            elif lo.get("Randomization") in (None, "None"):
                loop = {"rows": rows}
            else:
                raise ConvertError("block %r loops with randomization %r" % (b.get("Description"), lo.get("Randomization")))
        elif opts.get("Looping") not in (None, "None", "", False, "false"):
            raise ConvertError("block %r is a loop of kind %r (only fixed rows are supported)" % (b.get("Description"), opts.get("Looping")))
        qrand = None
        rq = opts.get("RandomizeQuestions")
        if rq not in (None, "false", False, ""):
            adv = (opts.get("Randomization") or {}).get("Advanced") or {}
            skip = ("QuestionsPerPage", "TotalRandSubset") + (("FixedOrder", "RandomizeAll") if rq == "Advanced" else ())
            extra = {k: v for k, v in adv.items() if k not in skip and v not in ([], None, {})}
            if extra or adv.get("QuestionsPerPage") not in (0, "0", None):
                raise ConvertError("block %r randomizes its questions with settings the spec cannot express (%s)"
                                   % (b.get("Description"), sorted(extra) or "questions per page"))
            if rq == "Advanced":
                qids = [el["QuestionID"] for el in b.get("BlockElements") or [] if el.get("Type") == "Question"]
                qrand = self.advanced_layout(adv, qids, "block %r" % b.get("Description"), name=lambda q: self.tag[q])
            elif rq == "RandomWithXPerPage":
                qrand = True
            elif rq == "RandomWithOnlyX":
                qrand = {"show": int(adv.get("TotalRandSubset"))}
            else:
                raise ConvertError("block %r randomizes its questions as %r" % (b.get("Description"), rq))
        items = []
        for el in b.get("BlockElements") or []:
            try:
                if el["Type"] == "Page Break":
                    items.append({"page_break": True})
                elif el["Type"] == "Question":
                    items.append(self.question(self.payloads[el["QuestionID"]]))
                else:
                    raise ConvertError("block %s has a %s element" % (b["ID"], el["Type"]))
            except (ConvertError, KeyError, TypeError, ValueError) as e:
                if not self.collect:
                    raise
                self.problems.append(("block %r" % b.get("Description"), unexpected(e)))
        key = re.sub(r"0+$", "", b["ID"][3:]) or "block%d" % n
        out = {"id": key, "label": b.get("Description") or key, "items": items}
        if loop:
            out["loop"] = loop
        if qrand is not None:
            nq = sum(1 for i in items if "tag" in i)
            if isinstance(qrand, dict) and (qrand.get("show") or 0) > nq:
                self.notes.append("block %r shows %d random questions but has only %d; set to %d"
                                  % (b.get("Description"), qrand["show"], nq, nq))
                qrand = {"show": nq}
            if any(i.get("page_break") for i in items):
                self.notes.append("page breaks in randomized block %r were removed" % b.get("Description"))
                items[:] = [i for i in items if not i.get("page_break")]
            out["randomize_questions"] = qrand
        return out

    # -- flow -------------------------------------------------------------------
    def condition(self, c):
        if c.get("QuestionIsInLoop") == "yes":
            blk, _, row = (c.get("LoopAndMergeLoops") or "").partition(",")
            qid = c.get("QuestionID")
            if (c.get("Operator") == "Displayed" and row.isdigit()
                    and c.get("LeftOperand") == "q://%s_%s/QuestionDisplayed" % (row, qid)):
                return {"question": self.tag[qid], "displayed_in_row": int(row)}
            raise ConvertError("a condition on a looped question (%s, loop %r) is not supported; only "
                               "'displayed in row N' is" % (c.get("Operator"), row))
        if c.get("LogicType") == "Question":
            m = re.match(r"^q://(QID\d+)/SelectableChoice/(\d+)$", c.get("ChoiceLocator", ""))
            if not m:
                raise ConvertError("unsupported branch locator %r" % c.get("ChoiceLocator"))
            op = {"Selected": "selected", "NotSelected": "not_selected"}.get(c.get("Operator"))
            if not op:
                raise ConvertError("unsupported operator %r" % c.get("Operator"))
            out = {"question": self.tag[m.group(1)], "choice": int(m.group(2))}
            if op != "selected":
                out["op"] = op
            return out
        if c.get("LogicType") == "DeviceType" and c.get("Operator") == "Is" and c.get("LeftOperand") == "mobile":
            return {"device": "mobile"}
        if c.get("LogicType") == "EmbeddedField" and c.get("Operator") in ("EqualTo", "NotEqualTo"):
            return {"field": c["LeftOperand"], "equals" if c["Operator"] == "EqualTo" else "not_equals": c.get("RightOperand")}
        raise ConvertError("unsupported branch condition %s/%s" % (c.get("LogicType"), c.get("Operator")))

    def logic(self, logic, where):
        """BranchLogic or DisplayLogic -> spec condition."""
        groups = [k for k in logic if k not in ("Type", "inPage")]
        if groups != ["0"]:
            raise ConvertError("%s has several condition groups" % where)
        group = logic["0"]
        conds = [group[k] for k in sorted((k for k in group if k != "Type"), key=int)]
        parsed = [self.condition(c) for c in conds]
        if len(parsed) == 1:
            return parsed[0]
        conj = {conds[i].get("Conjuction") for i in range(1, len(conds))}
        if len(conj) != 1 or conj - {"Or", "And"}:
            raise ConvertError("%s mixes And/Or" % where)
        return {"any" if conj == {"Or"} else "all": parsed}

    def flow(self, n):
        t = n["Type"]
        if t in ("Standard", "Block"):
            if n["ID"] not in self.block_key:
                raise ConvertError("the flow shows block %s, which could not be converted" % n["ID"])
            return {"block": self.block_key[n["ID"]]}
        if t == "EmbeddedData":
            if any(fid == n["FlowID"] for fid, _ in self.token_sets):
                return {"set_variant": dict(self.token_sets)[n["FlowID"]]}
            placeholder = "Create New Field or Choose From Dropdown..."
            if any(f["Field"] == placeholder for f in n["EmbeddedData"]):
                # Seen in real exports: a field added in the editor and never named. Inactive.
                self.notes.append("an unnamed embedded data field in %s was dropped" % n["FlowID"])
            vals = {f["Field"]: (self.pipes(f["Value"]) if "Value" in f else None)
                    for f in n["EmbeddedData"] if not self.is_token(f["Field"]) and f["Field"] != placeholder}
            for f in vals:
                if f not in self.fields:
                    self.fields.append(f)
            return {"set": vals} if vals else None
        if t == "Branch":
            cond = self.logic(n["BranchLogic"], "branch %s" % n["FlowID"])
            return {"if": cond, "then": self.flow_list(n.get("Flow") or []), "description": n.get("Description", "")}
        if t == "BlockRandomizer":
            return {"randomize": self.flow_list(n["Flow"]), "subset": int(n["SubSet"]), "even": bool(n.get("EvenPresentation"))}
        if t == "Group":
            return {"group": self.flow_list(n["Flow"]), "description": n.get("Description", "")}
        if t == "EndSurvey":
            o = n.get("Options") or {}
            if n.get("EndingType") == "Advanced" and o.get("SurveyTermination") == "Redirect":
                return {"end": {"redirect": self.pipes(o.get("EOSRedirectURL", ""))}}
            if o.get("EOSMessage"):
                # The text is not in the file: it is a message in the account's library
                # (MS_... in library UR_...), so no file can carry it to another account.
                raise ConvertError("end of survey %s shows a custom message from the account's message library; "
                                   "the text is not in the .qsf. Put the text in a last block and use the "
                                   "default end, or set the message again in Qualtrics" % n["FlowID"])
            if o:
                raise ConvertError("end of survey %s has options the spec cannot express" % n["FlowID"])
            return {"end": "default"}
        raise ConvertError("flow element type %s is not supported" % t)

    def flow_list(self, lst):
        out = []
        for n in lst:
            try:
                x = self.flow(n)
            except (ConvertError, KeyError, TypeError, ValueError) as e:
                if not self.collect:
                    raise
                self.problems.append(("flow %s" % n.get("FlowID"), unexpected(e)))
                continue
            if x is not None:
                out.append(x)
        return out

    def convert(self):
        self.block_key = {}
        blocks = []
        in_flow = set()
        def walk(n):
            if n.get("Type") in ("Standard", "Block"):
                in_flow.add(n.get("ID"))
            for c in n.get("Flow") or []:
                walk(c)
        walk(self.root)
        for b in self.blocks:
            if b.get("Type") == "Trash":
                if b.get("BlockElements"):
                    self.notes.append("questions in the Trash block were dropped")
                continue
            if b["ID"] not in in_flow:
                self.notes.append("block %r is not in the survey flow (never shown) and was dropped" % b.get("Description"))
                continue
            try:
                spec_b = self.block(b, len(blocks) + 1)
            except (ConvertError, KeyError, TypeError, ValueError) as e:
                if not self.collect:
                    raise
                self.problems.append(("block %r" % b.get("Description"), unexpected(e)))
                continue
            self.block_key[b["ID"]] = spec_b["id"]
            blocks.append(spec_b)
        self.fields = []
        flow = self.flow_list(self.root["Flow"])
        entry = self.qsf["SurveyEntry"]
        spec = {"spec_version": 1,
                "survey": {"name": entry.get("SurveyName", ""), "language": entry.get("SurveyLanguage", "EN")}}
        rtl_lang = str(spec["survey"]["language"]).upper().split("-")[0] in build_qsf.RTL_LANGUAGES
        if self.rtl:
            spec["survey"]["direction"] = "rtl"
            if self.unwrapped:
                self.notes.append("%d question text(s) had no dir=rtl wrapper; the rebuild wraps all of them" % self.unwrapped)
        elif rtl_lang:
            spec["survey"]["rtl_wrapper"] = False     # right-to-left language, texts not wrapped
        opts = {}
        for k, o in OPT_BACK.items():
            v = self.so.get(k)
            if v is None:
                continue
            if o in ("back_button", "save_and_continue"):
                v = v in ("true", True)
            elif o == "anonymize":
                v = v == "Yes"
            opts[o] = v
        if opts.get("title") == spec["survey"]["name"]:
            opts.pop("title")
        spec["survey"]["options"] = opts
        if self.prefix:
            spec["variants"] = {"names": self.names, "default": self.names[0], "field_prefix": self.prefix}
        spec["embedded_data"] = self.fields
        if self.notes:
            spec["notes"] = self.notes
        spec["blocks"] = blocks
        spec["flow"] = flow
        return spec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("qsf")
    ap.add_argument("--out", required=True)
    ap.add_argument("--variant-prefix")
    ap.add_argument("--variant-names", nargs="+")
    ap.add_argument("--drop-javascript", action="store_true",
                    help="convert questions that carry JavaScript without it, and list them in the notes")
    a = ap.parse_args(argv)
    with open(a.qsf, encoding="utf-8") as f:
        qsf = json.load(f)
    try:
        spec = Converter(qsf, a.variant_prefix, a.variant_names, a.drop_javascript).convert()
    except ConvertError as e:
        print("error: %s" % e)
        return 2
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("wrote %s (%d blocks, %d questions)" % (a.out, len(spec["blocks"]),
          sum(1 for b in spec["blocks"] for i in b["items"] if "tag" in i)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
