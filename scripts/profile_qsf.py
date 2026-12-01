#!/usr/bin/env python3
"""Report what a Qualtrics survey file uses and what this skill can rebuild.

Usage:
    python3 profile_qsf.py survey.qsf [more.qsf ...] [--drop-javascript]

For each file: question types (supported or not), flow elements, every feature that
would stop qsf_to_spec.py (grouped, with counts and example locations), and the
self-check summary. Use it before converting an existing survey, or to see what a
new template export contains.

Exit code 0 when every file can be converted, 1 otherwise.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_qsf    # noqa: E402
import check_qsf    # noqa: E402
import qsf_to_spec  # noqa: E402

SUPPORTED = set(build_qsf.TYPES.values()) | {(build_qsf.TYPES[t][0],) + v for (t, _), v in build_qsf.LAYOUTS.items()}


def label(k):
    return "/".join(x for x in k if x)


def generic(msg):
    """Group similar problems: drop question ids, tags in parentheses and quoted names."""
    m = re.sub(r"QID\d+ \([^)]*\)", "<question>", msg)
    m = re.sub(r"'[^']*'", "<name>", m)
    m = re.sub(r"\bFL_\d+\b", "<flow>", m)
    m = re.sub(r"\bBL_\w+", "<block>", m)
    return m


def profile(qsf, drop_js=False):
    els = qsf["SurveyElements"]
    bl = next(e for e in els if e["Element"] == "BL")["Payload"]
    blocks = list(bl.values()) if isinstance(bl, dict) else list(bl)
    live = {el.get("QuestionID") for b in blocks if b.get("Type") != "Trash" for el in b.get("BlockElements") or []}
    sq = [e["Payload"] for e in els if e["Element"] == "SQ" and e["Payload"]["QuestionID"] in live]
    types = Counter((p["QuestionType"], p["Selector"], p.get("SubSelector")) for p in sq)
    flow = Counter()

    def walk(n):
        flow[n.get("Type")] += 1
        for c in n.get("Flow") or []:
            walk(c)
    walk(next(e for e in els if e["Element"] == "FL")["Payload"])
    conv = qsf_to_spec.Converter(qsf, drop_js=drop_js, collect=True)
    try:
        conv.convert()
        fatal = None
    except qsf_to_spec.ConvertError as e:      # problems outside blocks and flow
        fatal = str(e)
    groups = defaultdict(list)
    for where, msg in conv.problems:
        groups[generic(msg)].append(where)
    return {"questions": len(sq), "types": types, "flow": flow, "groups": groups, "fatal": fatal,
            "notes": conv.notes, "checks": check_qsf.check(qsf)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("qsf", nargs="+")
    ap.add_argument("--drop-javascript", action="store_true", help="count JavaScript as removable, as qsf_to_spec.py would")
    a = ap.parse_args(argv)
    ok = True
    for path in a.qsf:
        with open(path, encoding="utf-8") as f:
            r = profile(json.load(f), a.drop_javascript)
        print("== %s: %d questions in use" % (path, r["questions"]))
        print("question types:")
        for k, v in r["types"].most_common():
            print("   %-30s %5d  %s" % (label(k), v, "ok" if k in SUPPORTED else "NOT SUPPORTED"))
        print("flow elements: %s" % ", ".join("%s %d" % kv for kv in r["flow"].most_common()))
        if r["fatal"]:
            print("cannot convert at all: %s" % r["fatal"])
        if r["groups"]:
            print("what stops a conversion (%d places):" % sum(len(v) for v in r["groups"].values()))
            for msg, wheres in sorted(r["groups"].items(), key=lambda kv: -len(kv[1])):
                ex = ", ".join(sorted(set(wheres))[:3])
                print("   %4d x %s  [e.g. %s]" % (len(wheres), msg, ex))
        if not r["groups"] and not r["fatal"]:
            print("conversion: possible" + (" (with notes: %d)" % len(r["notes"]) if r["notes"] else ""))
        else:
            ok = False
        print("self-checks: %s" % check_qsf.summarize(r["checks"]))
        print()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
