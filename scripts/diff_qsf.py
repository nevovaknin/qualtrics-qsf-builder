#!/usr/bin/env python3
"""Compare two Qualtrics survey files structurally.

Usage:
    python3 diff_qsf.py old.qsf new.qsf [--ignore-descriptions]

Compares what a participant and the data file would see: questions (by data
export tag), blocks, the flow, embedded data and survey options. Internal
identifiers are ignored: QIDs and block IDs are replaced by tags and block
descriptions, flow IDs are dropped, and embedded-data tokens are replaced by the
values they can take, so two files whose tokens are numbered differently compare
equal when the words are the same.

Exit code 0 when no difference is found, 1 otherwise.
"""
import argparse
import difflib
import json
import re
import sys

FIELD_RE = re.compile(r"\$\{e://Field/([^}]+)\}")
QREF_RE = re.compile(r"\$\{q://(QID\d+)/")

# Payload keys compared for each question: the ones that change what participants see or
# what the data file holds. Other keys (QuestionText_Unsafe, SearchSource, NextAnswerId ...)
# come and go between questions of the same type in real exports and are not compared.
Q_KEYS = ("QuestionType", "Selector", "SubSelector", "QuestionText", "Choices", "ChoiceOrder", "Answers",
          "AnswerOrder", "Labels", "RecodeValues", "Validation", "Configuration", "DisplayLogic", "SkipLogic",
          "Randomization", "QuestionJS", "ChoiceDataExportTags", "DefaultChoices", "DataVisibility")


def normalize(key, v):
    """Remove differences that real exports show without any effect."""
    if key == "Validation" and isinstance(v, dict) and isinstance(v.get("Settings"), dict):
        st = dict(v["Settings"])
        if st.get("ForceResponse") == "OFF":
            st.pop("ForceResponseType", None)      # meaningless when the response is optional
        return dict(v, Settings=st)
    if key in ("Choices", "Answers") and isinstance(v, dict):
        # ExclusiveAnswer false is the same as no ExclusiveAnswer.
        return {k: ({kk: vv for kk, vv in c.items() if not (kk == "ExclusiveAnswer" and vv is False)}
                    if isinstance(c, dict) else c) for k, c in v.items()}
    if key in ("ChoiceOrder", "AnswerOrder") and isinstance(v, list):
        return [str(x) for x in v]
    if key in ("DefaultChoices", "ChoiceDataExportTags") and v in (None, False):
        return False
    if key == "DataVisibility" and (v is None or v == {"Private": False, "Hidden": False}):
        return None
    if key == "Randomization" and isinstance(v, dict) and v.get("Type") in (None, "None") and not v.get("Advanced"):
        return None
    if key == "Randomization" and isinstance(v, dict) and isinstance(v.get("Advanced"), dict):
        adv = {k: ([x[i] for i in sorted(x, key=int)] if isinstance(x, dict) and all(str(i).isdigit() for i in x) else x)
               for k, x in v["Advanced"].items()}
        if isinstance(adv.get("RandomizeAll"), list):
            adv["RandomizeAll"] = sorted(str(x) for x in adv["RandomizeAll"])
        if isinstance(adv.get("FixedOrder"), list):
            adv["FixedOrder"] = [str(x) for x in adv["FixedOrder"]]    # ids as ints or strings
        return dict(v, Advanced=adv)
    if key in ("DisplayLogic", "SkipLogic") and isinstance(v, dict):
        # Condition descriptions are generated display text.
        return json.loads(re.sub(r'"Description": "(?:[^"\\]|\\.)*"', '"Description": ""', json.dumps(v)))
    return v


class Canon:
    def __init__(self, qsf):
        els = qsf["SurveyElements"]
        self.entry = qsf["SurveyEntry"]
        bl = next(e for e in els if e["Element"] == "BL")["Payload"]
        self.blocks = list(bl.values()) if isinstance(bl, dict) else list(bl)
        # Only questions that can be shown (not in the Trash) are compared.
        live = {el.get("QuestionID") for b in self.blocks if b.get("Type") != "Trash"
                for el in b.get("BlockElements") or []}
        all_sq = [e["Payload"] for e in els if e["Element"] == "SQ"]
        # Tags name the questions. A repeated tag gets a suffix, as in qsf_to_spec.py.
        self.tag, seen = {}, set()
        for p in all_sq:
            tag, n = p["DataExportTag"], 1
            while tag in seen:
                n += 1
                tag = "%s_%d" % (p["DataExportTag"], n)
            seen.add(tag)
            self.tag[p["QuestionID"]] = tag
        self.sq = [p for p in all_sq if p["QuestionID"] in live]
        self.bdesc = {b["ID"]: b.get("Description", b["ID"]) for b in self.blocks}
        self.root = next(e for e in els if e["Element"] == "FL")["Payload"]
        self.so = next(e for e in els if e["Element"] == "SO")["Payload"]
        self.kinds = sorted({e["Element"] for e in els})
        # Values each embedded field is assigned anywhere in the flow, in flow order.
        self.values = {}
        def walk(n):
            if n.get("Type") == "EmbeddedData":
                for f in n["EmbeddedData"]:
                    if "Value" in f:
                        self.values.setdefault(f["Field"], []).append(f["Value"])
            for c in n.get("Flow") or []:
                walk(c)
        walk(self.root)
        text = json.dumps(self.sq, ensure_ascii=False)
        self.text_fields = set(FIELD_RE.findall(text))

    def field(self, name):
        """Tokens used in question text are shown by their values, not their names."""
        if name in self.text_fields and name in self.values:
            return "{%s}" % "|".join(self.values[name])
        return "{field:%s}" % name

    def s(self, x):
        """Canonical form of any JSON value: QIDs as tags, tokens as values."""
        t = json.dumps(x, ensure_ascii=False, sort_keys=True)
        t = FIELD_RE.sub(lambda m: self.field(m.group(1)), t)
        t = QREF_RE.sub(lambda m: "${q://%s/" % self.tag.get(m.group(1), m.group(1)), t)
        t = re.sub(r"\bQID\d+\b", lambda m: self.tag.get(m.group(0), m.group(0)), t)
        return t

    def questions(self):
        out = {}
        for p in self.sq:
            out[self.tag[p["QuestionID"]]] = {k: self.s(normalize(k, p.get(k))) for k in Q_KEYS}
        return out

    def block_lines(self):
        lines = []
        for b in self.blocks:
            if b.get("Type") == "Trash":
                continue
            els = ["|" if e["Type"] == "Page Break" else self.tag.get(e.get("QuestionID"), e.get("QuestionID"))
                   for e in b.get("BlockElements") or []]
            line = "%s: %s" % (b.get("Description"), " ".join(els))
            o = b.get("Options") or {}
            if o.get("RandomizeQuestions") not in (None, "false", False):
                adv = {k: v for k, v in ((o.get("Randomization") or {}).get("Advanced") or {}).items() if v not in ([], None, {})}
                # Lists written as objects with numeric keys are the same lists.
                adv = {k: ([v[x] for x in sorted(v, key=int)] if isinstance(v, dict) and all(str(x).isdigit() for x in v) else v)
                       for k, v in adv.items()}
                # Question ids become tags, so files that number questions differently compare equal.
                for k in ("FixedOrder", "RandomizeAll"):
                    if isinstance(adv.get(k), list):
                        adv[k] = [self.tag.get(str(x), str(x)) for x in adv[k]]
                if isinstance(adv.get("RandomizeAll"), list):
                    adv["RandomizeAll"] = sorted(adv["RandomizeAll"])   # shuffled anyway: order is meaningless
                line += " | random questions %s %s" % (o.get("RandomizeQuestions"), json.dumps(adv, sort_keys=True))
            if o.get("Looping") not in (None, "None"):
                line += " | loop %s %s" % (o.get("Looping"), json.dumps(o.get("LoopingOptions"), sort_keys=True, ensure_ascii=False))
            lines.append(line)
        return lines

    def cond(self, c):
        if c.get("LogicType") == "Question":
            loc = c.get("ChoiceLocator", "")
            m = re.match(r"q://(QID\d+)/SelectableChoice/(\d+)", loc)
            q = self.tag.get(c.get("QuestionID"), c.get("QuestionID"))
            if m:
                p = next(x for x in self.sq if x["QuestionID"] == m.group(1))
                disp = self.s(p["Choices"].get(m.group(2), {}).get("Display"))
                return "%s %s choice %s %s" % (q, c.get("Operator"), m.group(2), disp)
            loc = re.sub(r"\bQID\d+\b", lambda m: self.tag.get(m.group(0), m.group(0)), loc)
            extra = " loop %s" % c["LoopAndMergeLoops"].split(",")[-1] if c.get("LoopAndMergeLoops") else ""
            return "%s %s %s%s" % (q, c.get("Operator"), loc, extra)
        return "%s %s %s %s" % (c.get("LogicType"), c.get("LeftOperand"), c.get("Operator"), c.get("RightOperand"))

    def flow_lines(self, ignore_desc=False):
        lines = []
        def walk(n, d):
            t, pad = n["Type"], "  " * d
            if t in ("Standard", "Block"):
                lines.append(pad + "block " + self.bdesc.get(n["ID"], n["ID"]))
            elif t == "EmbeddedData":
                parts = []
                for f in n["EmbeddedData"]:
                    if f["Field"] in self.text_fields and f["Field"] in self.values:
                        parts.append("<token %s>" % "|".join(self.values[f["Field"]]))
                    else:
                        parts.append("%s=%s" % (f["Field"], f.get("Value", "<unset>")))
                lines.append(pad + "set " + "; ".join(sorted(parts)))
            elif t == "Branch":
                g = n["BranchLogic"]["0"]
                conds = []
                for k in sorted((k for k in g if k != "Type"), key=int):
                    c = g[k]
                    conds.append(("%s " % c["Conjuction"] if "Conjuction" in c else "") + self.cond(c))
                desc = "" if ignore_desc else " [%s]" % n.get("Description", "")
                lines.append(pad + "if " + " ".join(conds) + desc)
            elif t == "BlockRandomizer":
                # A missing EvenPresentation means the same as false.
                lines.append(pad + "randomize %s of %d, even=%s" % (n.get("SubSet"), len(n.get("Flow") or []), bool(n.get("EvenPresentation"))))
            elif t == "Group":
                lines.append(pad + "group" + ("" if ignore_desc else " [%s]" % n.get("Description", "")))
            elif t == "EndSurvey":
                lines.append(pad + "end " + self.s(n.get("Options") or "default"))
            else:
                lines.append(pad + t)
            for c in n.get("Flow") or []:
                walk(c, d + 1)
        for n in self.root["Flow"]:
            walk(n, 0)
        return lines


def diff(a, b, ignore_desc=False):
    A, B = Canon(a), Canon(b)
    out = []
    qa, qb = A.questions(), B.questions()
    for t in sorted(set(qa) - set(qb)):
        out.append("question %s only in the first file" % t)
    for t in sorted(set(qb) - set(qa)):
        out.append("question %s only in the second file" % t)
    order_a = [A.tag[p["QuestionID"]] for p in A.sq]
    order_b = [B.tag[p["QuestionID"]] for p in B.sq]
    for t in [x for x in order_a if x in qb]:
        for k in qa[t]:
            if qa[t][k] != qb[t][k]:
                out.append("question %s: %s differs\n    first:  %s\n    second: %s" % (t, k, qa[t][k][:300], qb[t][k][:300]))
    for name, la, lb in (("blocks", A.block_lines(), B.block_lines()),
                         ("flow", A.flow_lines(ignore_desc), B.flow_lines(ignore_desc))):
        if la != lb:
            out.append("%s differ:\n%s" % (name, "\n".join(difflib.unified_diff(la, lb, "first", "second", lineterm="", n=1))))
    ta = sorted(tuple(v) for f, v in A.values.items() if f in A.text_fields)
    tb = sorted(tuple(v) for f, v in B.values.items() if f in B.text_fields)
    if ta != tb:
        out.append("token value sets differ: %d vs %d tokens; only first: %s; only second: %s" % (
            len(ta), len(tb), sorted(set(ta) - set(tb))[:10], sorted(set(tb) - set(ta))[:10]))
    for k in sorted(set(A.so) | set(B.so)):
        if k == "SurveyName":
            continue          # internal name, also in SurveyEntry
        if A.so.get(k) != B.so.get(k):
            out.append("survey option %s: %r vs %r" % (k, A.so.get(k), B.so.get(k)))
    for k in sorted(set(A.entry) | set(B.entry)):
        if A.entry.get(k) != B.entry.get(k):
            out.append("SurveyEntry %s: %r vs %r" % (k, A.entry.get(k), B.entry.get(k)))
    if A.kinds != B.kinds:
        out.append("element kinds: %s vs %s" % (A.kinds, B.kinds))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("first")
    ap.add_argument("second")
    ap.add_argument("--ignore-descriptions", action="store_true", help="ignore branch and group descriptions")
    a = ap.parse_args(argv)
    with open(a.first, encoding="utf-8") as f:
        x = json.load(f)
    with open(a.second, encoding="utf-8") as f:
        y = json.load(f)
    d = diff(x, y, a.ignore_descriptions)
    for line in d:
        print(line)
    print("%d difference(s)" % len(d))
    return 1 if d else 0


if __name__ == "__main__":
    sys.exit(main())
