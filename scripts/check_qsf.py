#!/usr/bin/env python3
"""Structural self-checks for a Qualtrics survey file (.qsf).

Usage:
    python3 check_qsf.py survey.qsf [--template export.qsf] [--json]

Works on any .qsf, not only on files made by build_qsf.py. Exit code 0 when
there are no errors (warnings are allowed), 1 when there is at least one error.

These checks catch broken references and bookkeeping mistakes. They cannot prove
that Qualtrics will accept the file: only an import and a preview can do that.
"""
import argparse
import json
import re
import sys
from collections import Counter

ERROR, WARNING, INFO = "error", "warning", "info"

FIELD_RE = re.compile(r"\$\{e://Field/([^}]+)\}")
QREF_RE = re.compile(r"\$\{q://(QID\d+)/([^}]*)\}")
PLACEHOLDER_RE = re.compile(r"\[\[(.+?)\]\]")
LOCATOR_RE = re.compile(r"^q://(QID\d+)/SelectableChoice/(\d+)$")

# Element kinds every importable survey file has.
REQUIRED_KINDS = ("BL", "FL", "SO", "QC")


def elements(qsf, kind):
    return [e for e in qsf.get("SurveyElements", []) if e.get("Element") == kind]


def block_list(bl_payload):
    """The BL payload is a dict keyed "1", "2", ... in most exports and a list in some."""
    if isinstance(bl_payload, dict):
        return list(bl_payload.values())
    return list(bl_payload or [])


def iter_flow(node):
    yield node
    for child in node.get("Flow") or []:
        yield from iter_flow(child)


def strings(obj):
    """Every string inside a JSON value."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v)


def logic_conditions(logic):
    """Yield (group_key, index_key, condition) for every expression in a logic object
    (a branch's BranchLogic or a question's DisplayLogic; both have the same shape)."""
    for gk, group in (logic or {}).items():
        if gk == "Type" or not isinstance(group, dict):
            continue
        for ck, cond in group.items():
            if ck == "Type" or not isinstance(cond, dict):
                continue
            yield gk, ck, cond


def _int_keys(d):
    out = []
    for k in d:
        try:
            out.append(int(k))
        except (TypeError, ValueError):
            pass
    return out


def check(qsf, template=None):
    """Return a list of (level, message)."""
    out = []

    def add(level, msg):
        out.append((level, msg))

    # ---------------------------------------------------------------- top level
    if not isinstance(qsf, dict) or "SurveyEntry" not in qsf or "SurveyElements" not in qsf:
        add(ERROR, "top level must be an object with SurveyEntry and SurveyElements")
        return out
    extra = set(qsf) - {"SurveyEntry", "SurveyElements"}
    if extra:
        add(WARNING, "unexpected top-level keys: %s" % sorted(extra))
    kinds = Counter(e.get("Element") for e in qsf["SurveyElements"])
    for k in REQUIRED_KINDS:
        if kinds[k] != 1:
            add(ERROR, "expected exactly one %s element, found %d" % (k, kinds[k]))
    if any(level == ERROR for level, _ in out):
        return out
    # Verified by import (2026-12): an empty SurveyBrandID makes Qualtrics refuse the file
    # with "Something went wrong and the project wasn't created". Any brand name works,
    # also another institution's.
    if not qsf["SurveyEntry"].get("SurveyBrandID"):
        add(ERROR, "SurveyEntry.SurveyBrandID is empty; Qualtrics refuses to import such a file. "
                   "Use the template's value from a real export")

    # ---------------------------------------------------------------- questions
    sqs = elements(qsf, "SQ")
    payloads = {}
    for e in sqs:
        p = e.get("Payload") or {}
        qid = p.get("QuestionID")
        if not qid:
            add(ERROR, "an SQ element has no Payload.QuestionID")
            continue
        if qid in payloads:
            add(ERROR, "duplicate QuestionID %s" % qid)
        payloads[qid] = p
        if e.get("PrimaryAttribute") != qid:
            add(ERROR, "%s: SQ PrimaryAttribute is %r, must equal the QuestionID" % (qid, e.get("PrimaryAttribute")))
        for key in ("QuestionType", "Selector", "QuestionText", "DataExportTag"):
            if key not in p:
                add(ERROR, "%s: payload has no %s" % (qid, key))
    tags = Counter(p.get("DataExportTag") for p in payloads.values())
    for tag, n in tags.items():
        if n > 1:
            # Qualtrics accepts duplicate tags (real exports have them), but the data
            # file then has ambiguous columns.
            add(WARNING, "data export tag %r is used by %d questions" % (tag, n))
    qc = elements(qsf, "QC")[0]
    if str(qc.get("SecondaryAttribute")) != str(len(sqs)):
        # Real exports often disagree here (QC counts every question ever created).
        add(WARNING, "QC says %s questions, the file has %d" % (qc.get("SecondaryAttribute"), len(sqs)))

    # Browser info (Meta/Browser) keeps Qualtrics' fixed labels in every real export; a file
    # with other labels was refused on import (2026-12).
    browser_labels = ["Browser", "Version", "Operating System", "Screen Resolution", "Flash Version",
                      "Java Support", "User Agent"]
    for qid, p in payloads.items():
        if p.get("QuestionType") == "Meta" and p.get("Selector") == "Browser":
            ch = p.get("Choices") or {}
            got = [ch[k].get("Display") for k in sorted(ch, key=lambda x: int(x)) if isinstance(ch[k], dict)]
            if got != browser_labels:
                add(ERROR, "%s: browser info must keep Qualtrics' labels %s; Qualtrics refuses other labels" % (qid, browser_labels))

    # choices, answers, recodes
    for qid, p in payloads.items():
        for ck, ok in (("Choices", "ChoiceOrder"), ("Answers", "AnswerOrder")):
            ch = p.get(ck)
            if not isinstance(ch, dict):
                continue
            for o in p.get(ok) or []:
                if str(o) not in ch:
                    add(ERROR, "%s: %s lists %s, which is not in %s" % (qid, ok, o, ck))
            nxt = p.get("NextChoiceId" if ck == "Choices" else "NextAnswerId")
            ids = _int_keys(ch)
            if ids and isinstance(nxt, int) and nxt <= max(ids):
                add(WARNING, "%s: %s is %s but the highest id in %s is %d" % (
                    qid, "NextChoiceId" if ck == "Choices" else "NextAnswerId", nxt, ck, max(ids)))
        rv = p.get("RecodeValues")
        if isinstance(rv, dict):
            target = p.get("Answers") if p.get("QuestionType") == "Matrix" else p.get("Choices")
            for k in rv:
                if not isinstance(target, dict) or k not in target:
                    add(ERROR, "%s: RecodeValues key %s has no matching choice" % (qid, k))

    # ---------------------------------------------------------------- blocks
    blocks = block_list(elements(qsf, "BL")[0].get("Payload"))
    block_ids = Counter(b.get("ID") for b in blocks)
    for bid, n in block_ids.items():
        if n > 1:
            add(ERROR, "duplicate block ID %s" % bid)
    placed = Counter()
    trash_q = set()
    for b in blocks:
        for el in b.get("BlockElements") or []:
            if el.get("Type") != "Question":
                continue
            qid = el.get("QuestionID")
            if qid not in payloads:
                add(ERROR, "block %s refers to %s, which does not exist" % (b.get("ID"), qid))
            if b.get("Type") == "Trash":
                trash_q.add(qid)
            else:
                placed[qid] += 1
    for qid in payloads:
        if placed[qid] == 0 and qid not in trash_q:
            add(ERROR, "question %s (%s) is not in any block" % (qid, payloads[qid].get("DataExportTag")))
        elif placed[qid] > 1:
            add(ERROR, "question %s is in %d blocks" % (qid, placed[qid]))
    if trash_q:
        add(INFO, "%d question(s) are in the Trash block: %s" % (len(trash_q), sorted(trash_q)))

    # ---------------------------------------------------------------- flow
    root = elements(qsf, "FL")[0].get("Payload") or {}
    if root.get("Type") != "Root":
        add(ERROR, "flow payload must have Type Root")
    nodes = list(iter_flow(root))
    fids = Counter(n.get("FlowID") for n in nodes)
    for fid, n in fids.items():
        if not fid:
            add(ERROR, "a flow element has no FlowID")
        elif n > 1:
            add(ERROR, "duplicate FlowID %s" % fid)
    nums = [int(f[3:]) for f in fids if f and re.match(r"^FL_\d+$", f)]
    count = (root.get("Properties") or {}).get("Count")
    if nums and isinstance(count, int) and count <= max(nums):
        add(WARNING, "flow Properties.Count is %d but FlowIDs go up to FL_%d" % (count, max(nums)))

    by_id = {b.get("ID"): b for b in blocks}
    in_flow = Counter()
    for n in nodes:
        t = n.get("Type")
        if t in ("Standard", "Block"):
            if n.get("ID") not in by_id:
                add(ERROR, "flow element %s refers to block %s, which does not exist" % (n.get("FlowID"), n.get("ID")))
            in_flow[n.get("ID")] += 1
        elif t == "BlockRandomizer":
            kids = len(n.get("Flow") or [])
            sub = n.get("SubSet")
            try:
                sub = int(sub)
            except (TypeError, ValueError):
                add(ERROR, "randomizer %s has no valid SubSet" % n.get("FlowID"))
                continue
            if not 1 <= sub <= kids:
                add(ERROR, "randomizer %s shows %d of %d elements" % (n.get("FlowID"), sub, kids))
    for b in blocks:
        if b.get("Type") == "Trash":
            continue
        has_q = any(el.get("Type") == "Question" for el in b.get("BlockElements") or [])
        if in_flow[b.get("ID")] == 0:
            add(ERROR if has_q else WARNING, "block %s (%s) is not in the flow" % (b.get("ID"), b.get("Description")))
        elif in_flow[b.get("ID")] > 1:
            add(INFO, "block %s (%s) appears %d times in the flow" % (b.get("ID"), b.get("Description"), in_flow[b.get("ID")]))
        if not has_q:
            add(WARNING, "block %s (%s) has no questions" % (b.get("ID"), b.get("Description")))

    # order in which questions are first shown (depth-first over the flow)
    order = {}
    for n in nodes:
        if n.get("Type") in ("Standard", "Block") and n.get("ID") in by_id:
            for el in by_id[n["ID"]].get("BlockElements") or []:
                if el.get("Type") == "Question":
                    order.setdefault(el.get("QuestionID"), len(order))

    # embedded data definitions
    defined = set()
    for n in nodes:
        if n.get("Type") == "EmbeddedData":
            for f in n.get("EmbeddedData") or []:
                defined.add(f.get("Field"))

    # branch logic and display logic share one structure and one set of rules
    def check_logic(logic, what, field_values_ok=True):
        conds = list(logic_conditions(logic))
        if not conds:
            add(ERROR, "%s has no conditions" % what)
        refs = []
        for i, (_, _, c) in enumerate(conds):
            # Qualtrics spells the multi-condition key "Conjuction" (sic). The correct
            # English spelling is silently ignored, so treat it as a mistake.
            if "Conjunction" in c:
                add(ERROR, "%s uses the key 'Conjunction'; Qualtrics expects its own spelling 'Conjuction'" % what)
            if i > 0 and "Conjuction" not in c:
                add(ERROR, "%s: condition %d has no Conjuction (And/Or)" % (what, i + 1))
            lt = c.get("LogicType")
            if lt == "Question":
                qid = c.get("QuestionID")
                if qid not in payloads:
                    add(ERROR, "%s refers to %s, which does not exist" % (what, qid))
                    continue
                refs.append(qid)
                loc = c.get("ChoiceLocator") or ""
                if not loc.startswith("q://%s/" % qid):
                    add(ERROR, "%s: ChoiceLocator %r does not point to %s" % (what, loc, qid))
                    continue
                # Other locator forms exist (text entry, matrix answers); only the
                # simple "SelectableChoice/N" form is checked against the choices.
                m = LOCATOR_RE.match(loc)
                if m and m.group(2) not in (payloads[qid].get("Choices") or {}):
                    add(ERROR, "%s: %s has no choice %s" % (what, qid, m.group(2)))
            elif lt == "EmbeddedField":
                if c.get("LeftOperand") not in defined:
                    add(ERROR, "%s tests embedded field %r, which is never defined in the flow" % (what, c.get("LeftOperand")))
        return refs

    for n in nodes:
        if n.get("Type") == "Branch":
            check_logic(n.get("BranchLogic"), "branch %s" % n.get("FlowID"))
    for qid, p in payloads.items():
        if p.get("DisplayLogic") and placed[qid]:     # questions in the Trash are never shown
            for ref in check_logic(p["DisplayLogic"], "display logic of %s" % qid):
                if ref == qid:
                    add(ERROR, "display logic of %s depends on the question itself" % qid)
                elif ref in order and qid in order and order[ref] > order[qid]:
                    add(WARNING, "display logic of %s depends on %s, which is shown later" % (qid, ref))

    # ---------------------------------------------------------------- piped text
    used_fields = {}
    for qid, p in payloads.items():
        if not placed[qid]:
            continue                                  # in the Trash: never shown
        for s in strings(p):
            for f in FIELD_RE.findall(s):
                used_fields.setdefault(f, qid)
            for ref, _ in QREF_RE.findall(s):
                if ref not in payloads:
                    add(ERROR, "%s pipes from %s, which does not exist" % (qid, ref))
                elif ref in order and qid in order and order[ref] > order[qid]:
                    add(WARNING, "%s pipes from %s, which is shown later in the flow" % (qid, ref))
    for n in nodes:
        if n.get("Type") == "EndSurvey":
            for s in strings(n.get("Options") or {}):
                for f in FIELD_RE.findall(s):
                    used_fields.setdefault(f, n.get("FlowID"))
    # A field used in text but never defined in the flow shows up empty. Surveys that
    # carry JavaScript may set fields from code, so there it is only a warning.
    has_js = any(p.get("QuestionJS") for p in payloads.values()) or "<script" in json.dumps(elements(qsf, "SO")[0].get("Payload"))
    for f, where in sorted(used_fields.items()):
        if f not in defined:
            add(WARNING if has_js else ERROR,
                "embedded field %r is used in %s but never defined in the flow" % (f, where))

    # ---------------------------------------------------------------- loop & merge
    loop_fields = {}
    for b in blocks:
        o = b.get("Options") or {}
        if o.get("Looping") == "Static":
            st = (o.get("LoopingOptions") or {}).get("Static") or {}
            widths = {len(r) for r in st.values()}
            if not st or len(widths) != 1:
                add(ERROR, "loop block %s needs rows with the same number of fields" % b.get("ID"))
            loop_fields[b.get("ID")] = max(widths) if widths else 0
    block_of_q = {el.get("QuestionID"): b.get("ID") for b in blocks for el in b.get("BlockElements") or []}
    for qid, p in payloads.items():
        if not placed[qid]:
            continue
        for s_ in strings(p):
            for f in re.findall(r"\$\{lm://Field/(\d+)\}", s_):
                n = loop_fields.get(block_of_q.get(qid))
                if n is None:
                    add(ERROR, "%s pipes loop field %s but is not in a loop block" % (qid, f))
                elif int(f) > n:
                    add(ERROR, "%s pipes loop field %s; the loop has %d fields" % (qid, f, n))

    # ---------------------------------------------------------------- placeholders
    ph = set()
    for e in qsf["SurveyElements"]:
        if e.get("Element") in ("SQ", "FL", "SO"):
            for s in strings(e.get("Payload")):
                ph.update(PLACEHOLDER_RE.findall(s))
    for p_ in sorted(ph):
        add(WARNING, "open placeholder: [[%s]]" % p_)

    # ---------------------------------------------------------------- template structure
    if template is not None:
        if set(qsf) != set(template):
            add(ERROR, "top-level keys differ from the template: %s vs %s" % (sorted(qsf), sorted(template)))
        sk, tk = set(qsf["SurveyEntry"]), set(template.get("SurveyEntry", {}))
        if sk != tk:
            add(ERROR, "SurveyEntry keys differ from the template: missing %s, extra %s" % (sorted(tk - sk), sorted(sk - tk)))
        tkinds = {e.get("Element") for e in template.get("SurveyElements", [])} | {"SQ"}
        extra_k = set(kinds) - tkinds
        if extra_k:
            add(ERROR, "element kinds not in the template: %s" % sorted(extra_k))
        so, tso = elements(qsf, "SO")[0].get("Payload") or {}, (elements(template, "SO") or [{}])[0].get("Payload") or {}
        if set(so) != set(tso):
            add(WARNING, "survey option keys differ from the template: missing %s, extra %s" % (sorted(set(tso) - set(so)), sorted(set(so) - set(tso))))

    return out


def summarize(results):
    c = Counter(level for level, _ in results)
    return "%d error(s), %d warning(s), %d note(s)" % (c[ERROR], c[WARNING], c[INFO])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("qsf")
    ap.add_argument("--template", help="a Qualtrics export to compare the top-level structure with")
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    a = ap.parse_args(argv)
    try:
        with open(a.qsf, encoding="utf-8") as f:
            qsf = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print("error: cannot read %s as JSON: %s" % (a.qsf, e))
        return 1
    tpl = None
    if a.template:
        with open(a.template, encoding="utf-8") as f:
            tpl = json.load(f)
    res = check(qsf, tpl)
    if a.json:
        print(json.dumps([{"level": l, "message": m} for l, m in res], indent=1, ensure_ascii=False))
    else:
        for level, msg in res:
            print("%-7s %s" % (level, msg))
        print(summarize(res))
    return 1 if any(l == ERROR for l, _ in res) else 0


if __name__ == "__main__":
    sys.exit(main())
