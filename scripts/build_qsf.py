#!/usr/bin/env python3
"""Build a Qualtrics survey file (.qsf) from a survey spec and a template export.

Usage:
    python3 build_qsf.py spec.json --template export.qsf [--template more.qsf]
                         --out survey.qsf [--report report.md] [--strict]

The spec (JSON, see reference/spec_format.md) holds the content and the flow.
The template is a .qsf exported from Qualtrics. Every question payload is a deep
copy of a template question of the same QuestionType/Selector/SubSelector, with
the content replaced. Nothing about a question's structure is written from memory:
if the template has no question of a needed type, the build stops and says which
type to add.

Exit codes: 0 built and all checks passed, 1 built but self-checks found errors,
2 the spec or template is unusable (nothing written), 3 built but --strict and
placeholders are still open.
"""
import argparse
import copy
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_qsf  # noqa: E402  (same folder)

# LAYOUTS, NAME_RE, RTL_LANGUAGES and TYPES are also imported from here by qsf_to_spec.py.
from qsfkit.common import (KEEP_KINDS, LAYOUTS, NAME_RE, OPTIONS, PAGE_BREAK, PLACEHOLDER_RE,  # noqa: E402,F401
                           RTL_LANGUAGES, TAG_RE, TYPES, SpecError, fail)
from qsfkit.flow import FlowMixin  # noqa: E402
from qsfkit.questions import QuestionsMixin  # noqa: E402
from qsfkit.templates import Templates  # noqa: E402,F401
from qsfkit.text import TextRenderer  # noqa: E402

# ====================================================================== builder
class Builder(QuestionsMixin, FlowMixin):
    def __init__(self, spec, templates):
        self.spec, self.tpl = spec, templates
        self.tx = TextRenderer(spec)
        self.questions = []     # payloads in QID order
        self.by_tag = {}        # tag -> payload
        self.kind = {}          # tag -> spec type
        self.blocks = []        # (block key, BL id, description, elements)
        self.block_ids = {}     # spec block id -> BL id
        self.fid = 1
        self.notes = []
        self.placeholders = []  # (where, text)
        self.variant_sets = set()
        self.page_of = {}       # tag -> (block id, page number inside the block)
        self.block_of = {}      # tag -> spec block id
        self.loops = {}         # spec block id -> loop info or None
        self.spec_blocks = {}   # spec block id -> spec block
        self.qrand = {}         # spec block id -> {"show": n or None, "layout": [...] (optional)}
        self.in_display_logic = False
        self.cur_page = None
        self.pending_logic = []  # (payload, condition, where, page) for show_if

    # -- helpers --------------------------------------------------------------
    def next_fid(self):
        self.fid += 1
        return "FL_%d" % self.fid

    def scan_placeholders(self, obj, where):
        for s in check_qsf.strings(obj):
            for m in PLACEHOLDER_RE.findall(s):
                self.placeholders.append((where, m))

    # -- survey section --------------------------------------------------------
    def read_survey(self):
        sv = self.spec.get("survey")
        if not isinstance(sv, dict) or not sv.get("name"):
            fail("survey", "needs at least a 'name'")
        lang = str(sv.get("language", "EN")).upper()
        direction = sv.get("direction") or ("rtl" if lang.split("-")[0] in RTL_LANGUAGES else "ltr")
        if direction not in ("ltr", "rtl"):
            fail("survey.direction", "must be 'ltr' or 'rtl'")
        self.tx.direction = direction
        # The <div dir="rtl"> wrapper around question text. Qualtrics also sets the direction
        # from the survey language; real Hebrew exports exist with and without the wrapper.
        self.tx.rtl_wrapper = sv.get("rtl_wrapper", True)
        if not isinstance(self.tx.rtl_wrapper, bool):
            fail("survey.rtl_wrapper", "must be true or false")
        unknown_sv = sorted(set(sv) - {"name", "language", "direction", "options", "rtl_wrapper"})
        if unknown_sv:
            fail("survey", "unknown key(s) %s" % unknown_sv)
        self.lang = lang
        opts = sv.get("options") or {}
        unknown = sorted(set(opts) - set(OPTIONS))
        if unknown:
            fail("survey.options", "unknown option(s) %s; known: %s" % (unknown, sorted(OPTIONS)))
        ed = self.spec.get("embedded_data") or []
        if not isinstance(ed, list) or not all(isinstance(x, str) and NAME_RE.match(x) for x in ed):
            fail("embedded_data", "must be a list of field names (letters, digits, underscores)")
        if self.tx.variants and any(f.startswith(self.tx.prefix) for f in ed):
            fail("embedded_data", "field names may not start with the variant prefix %r" % self.tx.prefix)
        self.tx.fields = set(ed)
        self.declared = list(ed)

    # -- questions ---------------------------------------------------------------
    def assign_ids(self):
        blocks = self.spec.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            fail("blocks", "needs a non-empty list of blocks")
        n = 0
        seen_blocks = set()
        for bi, b in enumerate(blocks):
            where = "blocks[%d]" % bi
            if not isinstance(b, dict) or not b.get("id"):
                fail(where, "every block needs an 'id'")
            if b["id"] in seen_blocks:
                fail(where, "duplicate block id %r" % b["id"])
            seen_blocks.add(b["id"])
            for ii, it in enumerate(b.get("items") or []):
                w = "%s (%s) item %d" % (where, b["id"], ii + 1)
                if it.get("page_break"):
                    continue
                t, tag = it.get("type"), it.get("tag")
                if t not in TYPES:
                    fail(w, "unknown type %r; known types: %s" % (t, sorted(TYPES)))
                if not isinstance(tag, str) or not TAG_RE.match(tag):
                    fail(w, "needs a 'tag' (the data column name): no quotes, braces or backslashes, "
                            "no leading or trailing spaces. Short names like belief_pre are best")
                if tag in self.tx.qids:
                    fail(w, "duplicate tag %r" % tag)
                n += 1
                self.tx.qids[tag] = "QID%d" % n
                self.tx.kinds[tag] = t
                self.kind[tag] = t
                self.block_of[tag] = b["id"]
            self.loops[b["id"]] = self.read_loop(b.get("loop"), where + " (%s) loop" % b["id"]) if "loop" in b else None
            if "randomize_questions" in b:
                self.qrand[b["id"]] = self.read_qrand(b, where + " (%s)" % b["id"])
            # Block IDs look like BL_ plus 15 characters, as in Qualtrics.
            key = re.sub(r"[^A-Za-z0-9]", "", b["id"])[:15] or "block"
            bid = "BL_" + (key + "0" * 15)[:15]
            k = 1
            while bid in self.block_ids.values():
                k += 1
                bid = "BL_" + (key[:15 - len(str(k))] + "0" * 15)[:15 - len(str(k))] + str(k)
            self.block_ids[b["id"]] = bid

    @staticmethod
    def read_qrand(b, where):
        """Random question order in a block: true (all questions) or {"show": n} (n of them)."""
        r = b["randomize_questions"]
        items = b.get("items") or []
        nq = sum(1 for it in items if not it.get("page_break"))
        if any(it.get("page_break") for it in items):
            # Real exports randomize blocks without page breaks; how Qualtrics pages a
            # randomized block with page breaks is not verified.
            fail(where, "a block with randomize_questions cannot have page breaks")
        if "loop" in b:
            fail(where, "randomize_questions and loop cannot be combined")
        if r is True:
            return {"show": None}
        if isinstance(r, dict) and set(r) == {"show"} and isinstance(r["show"], int) and 1 <= r["show"] <= nq:
            return {"show": r["show"]}
        if isinstance(r, dict) and set(r) & {"fixed", "layout"}:
            tags = [it.get("tag") for it in items]
            return {"show": None, "layout": QuestionsMixin.read_layout(r, tags, where, "question tags")}
        fail(where, "randomize_questions is true, {\"show\": n} with n between 1 and %d, {\"fixed\": [tags]} "
                    "or {\"layout\": [tag or \"*\"]}" % nq)

    @staticmethod
    def read_loop(lp, where):
        """A Loop & Merge block: the block is shown once per row; {{loop:N}} is field N."""
        if not isinstance(lp, dict) or set(lp) - {"rows", "random_subset"}:
            fail(where, "a loop is {\"rows\": [[field 1, field 2, ...], ...], \"random_subset\": n (optional)}")
        rows = lp.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, list) and r for r in rows):
            fail(where, "'rows' must be a non-empty list of non-empty lists")
        if len({len(r) for r in rows}) != 1:
            fail(where, "every row needs the same number of fields")
        if not all(isinstance(v, str) for r in rows for v in r):
            fail(where, "loop field values must be strings")
        sub = lp.get("random_subset")
        if sub is not None and (not isinstance(sub, int) or not 1 <= sub <= len(rows)):
            fail(where, "random_subset must be between 1 and %d" % len(rows))
        return {"rows": rows, "random_subset": sub, "fields": len(rows[0])}

    def build_blocks(self):
        for bi, b in enumerate(self.spec["blocks"]):
            els = []
            self.cur_page = (b["id"], 0)
            loop = self.loops.get(b["id"])
            self.tx.loop_fields = loop["fields"] if loop else 0
            for ii, it in enumerate(b.get("items") or []):
                where = "blocks[%d] (%s) item %d" % (bi, b["id"], ii + 1)
                if it.get("page_break"):
                    if set(it) != {"page_break"}:
                        fail(where, "a page break item has only 'page_break': true")
                    els.append(PAGE_BREAK)
                    self.cur_page = (b["id"], self.cur_page[1] + 1)
                    continue
                self.page_of[it["tag"]] = self.cur_page
                self.new_question(it, where + " [%s]" % it["tag"])
                els.append(self.tx.qids[it["tag"]])
            if not any(e != PAGE_BREAK for e in els):
                fail("blocks[%d] (%s)" % (bi, b["id"]), "a block needs at least one question")
            unknown = set(b) - {"id", "label", "items", "loop", "randomize_questions"}
            if unknown:
                fail("blocks[%d] (%s)" % (bi, b["id"]), "unknown key(s) %s" % sorted(unknown))
            self.blocks.append((b["id"], self.block_ids[b["id"]], b.get("label") or b["id"], els))
            self.spec_blocks[b["id"]] = b
        self.tx.loop_fields = 0

    # -- assemble -------------------------------------------------------------------
    def build(self):
        if self.spec.get("spec_version") != 1:
            fail("spec_version", "must be 1")
        self.read_survey()
        self.assign_ids()
        self.build_blocks()
        root = self.build_flow()
        self.build_display_logic()
        self.scan_placeholders(self.spec, "spec")

        base = self.tpl.base
        sid = base["SurveyEntry"].get("SurveyID")
        bl_tpl = self.tpl.element("BL")["Payload"]
        bl_list = list(bl_tpl.values()) if isinstance(bl_tpl, dict) else list(bl_tpl)
        std = next((b for b in bl_list if b.get("Type") in ("Standard", "Default")), None)
        if std is None:
            fail("", "the template has no question block to copy")
        trash = next((b for b in bl_list if b.get("Type") == "Trash"), None)
        BL = {}
        if trash is not None:
            t = copy.deepcopy(trash)
            t["BlockElements"] = []
            BL["1"] = t
        for key, bid, desc, els in self.blocks:
            b = copy.deepcopy(std)
            b.update({"Type": "Standard", "SubType": "", "Description": desc, "ID": bid})
            for k in ("Looping", "LoopingOptions", "Randomization"):
                b.get("Options", {}).pop(k, None)
            loop = self.loops.get(key)
            if loop:
                # Loop & Merge as Qualtrics exports it: rows and fields numbered from 1.
                lo = {"Static": {str(r): {str(f): v for f, v in enumerate(row, 1)}
                                 for r, row in enumerate(loop["rows"], 1)}}
                if loop["random_subset"]:
                    lo.update({"Randomization": "Subset", "TotalRandSubset": str(loop["random_subset"])})
                else:
                    lo["Randomization"] = "None"
                b.setdefault("Options", {}).update({"Looping": "Static", "LoopingOptions": lo})
            qr = self.qrand.get(key)
            opts = b.setdefault("Options", {})
            if qr is None:
                opts["RandomizeQuestions"] = "false"
            elif qr.get("layout"):
                # Qualtrics' advanced question randomization, written as real exports write it.
                tags = [t for t in (it.get("tag") for it in self.spec_blocks[key]["items"]) if t]
                adv = self.advanced(qr["layout"], tags, lambda t: self.tx.qids[t])
                adv["QuestionsPerPage"] = 0
                opts.update({"RandomizeQuestions": "Advanced", "Randomization": {"Advanced": adv}})
            elif qr["show"] is None:
                # Random order of all questions, as real exports write it.
                opts.update({"RandomizeQuestions": "RandomWithXPerPage", "Randomization": {"Advanced": {"QuestionsPerPage": 0}}})
            else:
                # Show n questions drawn at random, as real exports write it.
                opts.update({"RandomizeQuestions": "RandomWithOnlyX",
                             "Randomization": {"Advanced": {"TotalRandSubset": str(qr["show"]), "QuestionsPerPage": 0}}})
            b["BlockElements"] = [{"Type": "Page Break"} if e == PAGE_BREAK else {"Type": "Question", "QuestionID": e}
                                  for e in els]
            BL[str(len(BL) + 1)] = b

        out = {k: copy.deepcopy(v) for k, v in base.items() if k != "SurveyElements"}
        out["SurveyEntry"]["SurveyName"] = self.spec["survey"]["name"]
        out["SurveyEntry"]["SurveyLanguage"] = self.lang
        els, self.dropped = [], set()
        for e in base["SurveyElements"]:
            k = e.get("Element")
            if k == "SQ":
                continue
            if k not in ("BL", "FL", "SO", "QC") + KEEP_KINDS:
                self.dropped.add(k)
                continue
            e = copy.deepcopy(e)
            if k == "BL":
                e["Payload"] = BL
            elif k == "FL":
                e["Payload"] = root
            elif k == "QC":
                e["SecondaryAttribute"] = str(len(self.questions))
            elif k == "SO":
                so = e["Payload"]
                so["SurveyName"] = self.spec["survey"]["name"]
                so["SurveyTitle"] = self.spec["survey"]["name"]
                so["AvailableLanguages"] = {self.lang: []}
                for ok, v in (self.spec["survey"].get("options") or {}).items():
                    so_key, conv = OPTIONS[ok]
                    so[so_key] = conv(v)
            els.append(e)
        for p in self.questions:
            els.append({"SurveyID": sid, "Element": "SQ", "PrimaryAttribute": p["QuestionID"],
                        "SecondaryAttribute": p["DataExportTag"], "TertiaryAttribute": None, "Payload": p})
        out["SurveyElements"] = els
        return out


# ====================================================================== report
def write_report(path, spec_path, out_path, b, results):
    sv = b.spec["survey"]
    L = ["# Build report: %s" % sv["name"], "",
         "- Spec: `%s`" % spec_path, "- Output: `%s`" % out_path,
         "- Templates: %s" % ", ".join("`%s`" % p for p in b.tpl.paths), "",
         "## Summary", "",
         "- Language %s, direction %s" % (b.lang, b.tx.direction),
         "- %d questions in %d blocks, %d flow elements" % (len(b.questions), len(b.blocks), b.fid - 1),
         "- Embedded data fields: %s" % (", ".join(b.declared) or "none"),
         "- Variant tokens: %d%s" % (len(b.tx.tokens), (" (variants %s, default %s)" % (b.tx.variants, b.tx.variants[0])) if b.tx.variants else ""),
         "", "## Question types and the template payload each was copied from", "",
         "| Qualtrics type | template file | template QID | keys removed from the copy |",
         "|---|---|---|---|"]
    for k, (tpath, qid, removed) in sorted(b.tpl.used.items(), key=lambda kv: str(kv[0])):
        L.append("| %s | `%s` | %s | %s |" % ("/".join(x for x in k if x), os.path.basename(tpath), qid, ", ".join(removed) or "-"))
    if b.dropped:
        L += ["", "Template element kinds not copied (they belong to the template survey): %s" % ", ".join(sorted(b.dropped))]
    L += ["", "## Placeholders still open", ""]
    seen = []
    for where, ph in b.placeholders:
        if ph not in seen:
            seen.append(ph)
    L += ["- [[%s]]" % ph for ph in seen] or ["- none"]
    L += ["", "## Notes", ""]
    L += ["- %s" % n for n in (b.spec.get("notes") or []) + b.notes] or ["- none"]
    L += ["", "## Self-checks (scripts/check_qsf.py)", "",
          "Result: %s" % check_qsf.summarize(results), ""]
    L += ["- %s: %s" % (lvl, msg) for lvl, msg in results if not msg.startswith("open placeholder")]
    L += ["", "## Checked by script", "",
          "- The file is valid JSON with the template's top-level structure and element kinds.",
          "- Every question is in exactly one block, every block is in the flow, every flow reference exists.",
          "- Question IDs, data export tags, block IDs and flow IDs are unique.",
          "- Every embedded-data field used in text or in a branch is defined in the flow.",
          "- Every piped answer refers to an existing question shown earlier.",
          "- Branch conditions point to existing questions and choices; multi-condition branches use Qualtrics' 'Conjuction' key.",
          "", "## Only a person can verify (import and preview in Qualtrics)", "",
          "1. Import the .qsf (Survey > Import from a QSF file). The import itself is the first test.",
          "2. Preview every path: each condition of each randomizer, each variant (for example each address form), each exit.",
          "3. Check that piped text and variant words appear correctly in context.",
          "4. Check text direction, line breaks and bold text on a phone and a desktop.",
          "5. Check forced responses and validation messages.",
          "6. Fill in the placeholders above and test the end-of-survey redirect with a test participant.",
          "7. Export a few preview responses and check the column names and recoded values."]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--template", action="append", required=True, help="Qualtrics export(s) to copy payloads from")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", help="default: next to --out, with .report.md")
    ap.add_argument("--strict", action="store_true", help="exit 3 if any [[...]] placeholder is left")
    a = ap.parse_args(argv)
    inputs = {os.path.realpath(x) for x in [a.spec] + a.template}
    report_path = a.report or os.path.splitext(a.out)[0] + ".report.md"
    for target in (a.out, report_path):
        if os.path.realpath(target) in inputs:
            print("error: refusing to overwrite an input file: %s" % target)
            return 2
    try:
        with open(a.spec, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print("error: cannot read spec %s: %s" % (a.spec, e))
        return 2
    try:
        b = Builder(spec, Templates(a.template))
        out = b.build()
    except SpecError as e:
        print("error: %s" % e)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    results = check_qsf.check(out, b.tpl.base)
    report = report_path
    write_report(report, a.spec, a.out, b, results)
    print("wrote %s (%d questions, %d blocks, %d variant tokens)" % (a.out, len(b.questions), len(b.blocks), len(b.tx.tokens)))
    print("report %s" % report)
    print("self-checks: %s" % check_qsf.summarize(results))
    for lvl, msg in results:
        if lvl == check_qsf.ERROR:
            print("  error: %s" % msg)
    if b.placeholders:
        print("open placeholders: %d (listed in the report)" % len({p for _, p in b.placeholders}))
    if any(l == check_qsf.ERROR for l, _ in results):
        return 1
    if a.strict and b.placeholders:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
