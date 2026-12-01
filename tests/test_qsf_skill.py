"""Tests for the qualtrics-qsf-builder scripts. Run: python3 -m unittest discover -s tests"""
import copy
import glob
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import build_qsf      # noqa: E402
import check_qsf      # noqa: E402
import diff_qsf       # noqa: E402
import qsf_to_spec    # noqa: E402
import strip_template  # noqa: E402

TEMPLATE = os.path.join(ROOT, "templates", "template.qsf")
EXAMPLES = sorted(glob.glob(os.path.join(ROOT, "examples", "*", "spec.json")))


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build(spec, templates=(TEMPLATE,)):
    """Build a spec dict in memory. Returns (qsf, builder)."""
    b = build_qsf.Builder(copy.deepcopy(spec), build_qsf.Templates(list(templates)))
    return b.build(), b


def errors(results):
    return [m for level, m in results if level == check_qsf.ERROR]


def quiet(fn, *args):
    with redirect_stdout(io.StringIO()):
        return fn(*args)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestExamples(unittest.TestCase):
    def test_there_are_examples(self):
        self.assertGreaterEqual(len(EXAMPLES), 4)

    def test_examples_build_and_pass_checks(self):
        tpl = load(TEMPLATE)
        before = sha(TEMPLATE)
        for spec_path in EXAMPLES:
            with self.subTest(example=os.path.basename(os.path.dirname(spec_path))):
                with tempfile.TemporaryDirectory() as d:
                    out = os.path.join(d, "survey.qsf")
                    code = quiet(build_qsf.main, [spec_path, "--template", TEMPLATE, "--out", out])
                    self.assertEqual(code, 0)
                    qsf = load(out)                                   # parses as JSON
                    self.assertEqual(errors(check_qsf.check(qsf, tpl)), [])
                    self.assertTrue(os.path.exists(os.path.join(d, "survey.report.md")))
                    # same top-level structure as the template
                    self.assertEqual(set(qsf), set(tpl))
                    self.assertEqual(set(qsf["SurveyEntry"]), set(tpl["SurveyEntry"]))
                    kinds = {e["Element"] for e in qsf["SurveyElements"]}
                    self.assertTrue(kinds <= {e["Element"] for e in tpl["SurveyElements"]} | {"SQ"})
                    # the committed example output is up to date and the build is deterministic
                    committed = os.path.join(os.path.dirname(spec_path), "survey.qsf")
                    self.assertEqual(qsf, load(committed), "rebuild examples (see README)")
        self.assertEqual(sha(TEMPLATE), before, "the build must never modify the template")

    def test_rtl_example_is_wrapped(self):
        qsf = load(os.path.join(ROOT, "examples", "arabic_rtl", "survey.qsf"))
        texts = [e["Payload"]["QuestionText"] for e in qsf["SurveyElements"]
                 if e["Element"] == "SQ" and e["Payload"]["QuestionType"] != "Timing"]
        self.assertTrue(all(t.startswith('<div dir="rtl"') for t in texts))
        self.assertEqual(qsf["SurveyEntry"]["SurveyLanguage"], "AR")

    def test_english_example_uses_tokens_and_piping(self):
        qsf, b = build(load(EXAMPLES[[os.path.basename(os.path.dirname(p)) for p in EXAMPLES].index("basic_en")]))
        self.assertEqual(len(b.tx.tokens), 1)
        text = json.dumps(qsf, ensure_ascii=False)
        self.assertIn("${e://Field/op_001}", text)
        self.assertIn("${q://QID4/ChoiceTextEntryValue}", text)
        self.assertIn('"Conjuction"', json.dumps(load(os.path.join(ROOT, "examples", "arabic_rtl", "survey.qsf"))))


class TestRoundTrip(unittest.TestCase):
    def test_qsf_to_spec_and_back_is_identical(self):
        original = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))
        spec = qsf_to_spec.Converter(original, "op_", ["neutral", "man", "woman"]).convert()
        rebuilt, _ = build(spec)
        self.assertEqual(rebuilt, original)

    def test_every_example_round_trips(self):
        for spec_path in EXAMPLES:
            with self.subTest(example=os.path.basename(os.path.dirname(spec_path))):
                spec = load(spec_path)
                v = spec.get("variants") or {}
                names = [v["default"]] + [n for n in v["names"] if n != v["default"]] if v else None
                original = load(os.path.join(os.path.dirname(spec_path), "survey.qsf"))
                back = qsf_to_spec.Converter(original, v.get("field_prefix"), names).convert()
                rebuilt, _ = build(back)
                self.assertEqual(rebuilt, original)

    def test_arabic_round_trip(self):
        original = load(os.path.join(ROOT, "examples", "arabic_rtl", "survey.qsf"))
        spec = qsf_to_spec.Converter(original).convert()
        rebuilt, _ = build(spec)
        self.assertEqual(rebuilt, original)


class TestSpecErrors(unittest.TestCase):
    def base(self):
        return {"spec_version": 1, "survey": {"name": "t", "language": "EN"}, "embedded_data": ["f"],
                "blocks": [{"id": "b1", "items": [{"type": "text", "tag": "t1", "text": "hello"}]}],
                "flow": [{"block": "b1"}]}

    def assertSpecError(self, spec, fragment):
        with self.assertRaises(build_qsf.SpecError) as cm:
            build(spec)
        self.assertIn(fragment, str(cm.exception))

    def test_minimal_spec_builds(self):
        qsf, _ = build(self.base())
        self.assertEqual(errors(check_qsf.check(qsf)), [])

    def test_missing_template_type_names_the_type(self):
        # A template without multi-line text questions: the build names the missing type.
        tpl = load(TEMPLATE)
        tpl["SurveyElements"] = [e for e in tpl["SurveyElements"]
                                 if not (e["Element"] == "SQ" and e["Payload"]["Selector"] == "ML")]
        s = self.base()
        s["blocks"][0]["items"].append({"type": "long_text", "tag": "lt", "text": "x"})
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.qsf")
            with open(path, "w") as f:
                json.dump(tpl, f)
            with self.assertRaises(build_qsf.SpecError) as cm:
                build(s, templates=(path,))
        self.assertIn("the template has no TE/ML question", str(cm.exception))

    def test_variant_word_count_mismatch(self):
        s = self.base()
        s["variants"] = {"names": ["a", "b"]}
        s["blocks"][0]["items"][0]["text"] = {"a": "one two", "b": "one two three"}
        self.assertSpecError(s, "differ in word count")

    def test_variant_text_without_variants_section(self):
        s = self.base()
        s["blocks"][0]["items"][0]["text"] = {"a": "x", "b": "y"}
        self.assertSpecError(s, "no 'variants' section")

    def test_unknown_pipe_tag(self):
        s = self.base()
        s["blocks"][0]["items"][0]["text"] = "Hi {{answer:nobody}}"
        self.assertSpecError(s, "unknown question tag")

    def test_undeclared_field(self):
        s = self.base()
        s["flow"].insert(0, {"set": {"g": "1"}})
        self.assertSpecError(s, "not declared in embedded_data")

    def test_unknown_block_in_flow(self):
        s = self.base()
        s["flow"].append({"block": "nope"})
        self.assertSpecError(s, "unknown block")

    def test_block_not_in_flow(self):
        s = self.base()
        s["blocks"].append({"id": "b2", "items": [{"type": "text", "tag": "t2", "text": "x"}]})
        self.assertSpecError(s, "never placed in the flow")

    def test_duplicate_tag(self):
        s = self.base()
        s["blocks"][0]["items"].append({"type": "text", "tag": "t1", "text": "x"})
        self.assertSpecError(s, "duplicate tag")

    def test_branch_choice_out_of_range(self):
        s = self.base()
        s["blocks"][0]["items"].append({"type": "single", "tag": "q", "text": "?", "choices": ["a", "b"]})
        s["flow"].append({"if": {"question": "q", "choice": 3}, "then": [{"end": "default"}]})
        self.assertSpecError(s, "has no choice 3")

    def test_multi_condition_branch_uses_qualtrics_spelling(self):
        s = self.base()
        s["blocks"][0]["items"].append({"type": "single", "tag": "q", "text": "?", "choices": ["a", "b"]})
        s["flow"].append({"if": {"any": [{"question": "q", "choice": 1}, {"field": "f", "equals": "x"}]},
                          "then": [{"end": "default"}]})
        qsf, _ = build(s)
        text = json.dumps(qsf)
        self.assertIn('"Conjuction": "Or"', text)
        self.assertNotIn("Conjunction", text)

    def test_dropdown_layout_matches_real_export_key(self):
        # Real exports store a dropdown as MC/DL without a SubSelector.
        s = self.base()
        s["blocks"][0]["items"].append({"type": "single", "tag": "dd", "text": "?", "choices": ["a", "b"],
                                        "layout": "dropdown"})
        tpl = load(TEMPLATE)
        sq = next(e for e in tpl["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["Selector"] == "SAVR")
        dl = copy.deepcopy(sq)
        dl["Payload"].update({"Selector": "DL", "QuestionID": "QID99", "DataExportTag": "dl"})
        dl["Payload"].pop("SubSelector", None)
        dl["PrimaryAttribute"] = "QID99"
        tpl["SurveyElements"].append(dl)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tpl.qsf")
            with open(path, "w") as f:
                json.dump(tpl, f)
            qsf, _ = build(s, templates=(path,))
        p = next(e["Payload"] for e in qsf["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "dd")
        self.assertEqual((p["Selector"], p.get("SubSelector")), ("DL", None))

    def test_refuses_to_overwrite_inputs(self):
        spec_path = EXAMPLES[0]
        self.assertEqual(quiet(build_qsf.main, [spec_path, "--template", TEMPLATE, "--out", TEMPLATE]), 2)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(quiet(build_qsf.main, [spec_path, "--template", TEMPLATE, "--out",
                                                    os.path.join(d, "x.qsf"), "--report", spec_path]), 2)

    def test_strict_fails_on_placeholders(self):
        with tempfile.TemporaryDirectory() as d:
            code = quiet(build_qsf.main, [EXAMPLES[0], "--template", TEMPLATE, "--out", os.path.join(d, "x.qsf"), "--strict"])
        self.assertEqual(code, 3)


class TestChecker(unittest.TestCase):
    def setUp(self):
        self.qsf = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))

    def el(self, kind):
        return next(e for e in self.qsf["SurveyElements"] if e["Element"] == kind)

    def test_clean_example_has_no_errors(self):
        self.assertEqual(errors(check_qsf.check(self.qsf)), [])

    def test_question_not_in_block(self):
        blk = self.el("BL")["Payload"]["2"]
        blk["BlockElements"] = [e for e in blk["BlockElements"] if e.get("QuestionID") != "QID1"]
        self.assertTrue(any("QID1" in m and "not in any block" in m for m in errors(check_qsf.check(self.qsf))))

    def test_block_not_in_flow(self):
        fl = self.el("FL")["Payload"]
        fl["Flow"] = [n for n in fl["Flow"] if n.get("ID") != self.el("BL")["Payload"]["2"]["ID"]]
        self.assertTrue(any("is not in the flow" in m for m in errors(check_qsf.check(self.qsf))))

    def test_undefined_token(self):
        sq = next(e for e in self.qsf["SurveyElements"] if e["Element"] == "SQ")
        sq["Payload"]["QuestionText"] += " ${e://Field/nowhere}"
        self.assertTrue(any("'nowhere'" in m for m in errors(check_qsf.check(self.qsf))))

    def test_conjunction_misspelled_correctly(self):
        qsf = load(os.path.join(ROOT, "examples", "arabic_rtl", "survey.qsf"))
        s = json.dumps(qsf).replace('"Conjuction"', '"Conjunction"')
        self.assertTrue(any("Conjuction" in m for m in errors(check_qsf.check(json.loads(s)))))

    def test_empty_brand_is_an_error(self):
        # Verified by import: Qualtrics refuses a file whose SurveyBrandID is empty.
        self.qsf["SurveyEntry"]["SurveyBrandID"] = ""
        self.assertTrue(any("SurveyBrandID" in m for m in errors(check_qsf.check(self.qsf))))

    def test_browser_info_labels_are_checked(self):
        qsf = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))
        qsf["SurveyElements"].append({"SurveyID": "x", "Element": "SQ", "PrimaryAttribute": "QID99", "SecondaryAttribute": "b",
                                      "TertiaryAttribute": None, "Payload": {
                                          "QuestionID": "QID99", "DataExportTag": "b", "QuestionType": "Meta", "Selector": "Browser",
                                          "QuestionText": "x", "Choices": {"1": {"Display": "Choice 1", "TextEntry": 1}}}})
        self.assertTrue(any("browser info" in m for m in errors(check_qsf.check(qsf))))

    def test_missing_element(self):
        self.qsf["SurveyElements"] = [e for e in self.qsf["SurveyElements"] if e["Element"] != "FL"]
        self.assertTrue(errors(check_qsf.check(self.qsf)))

    def test_cli_exit_codes(self):
        path = os.path.join(ROOT, "examples", "basic_en", "survey.qsf")
        self.assertEqual(quiet(check_qsf.main, [path]), 0)
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.qsf")
            with open(bad, "w") as f:
                f.write("{not json")
            self.assertEqual(quiet(check_qsf.main, [bad]), 1)


class TestDiff(unittest.TestCase):
    def test_identical(self):
        a = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))
        self.assertEqual(diff_qsf.diff(a, a), [])

    def test_token_names_do_not_matter(self):
        spec = load(os.path.join(ROOT, "examples", "basic_en", "spec.json"))
        a, _ = build(spec)
        spec["variants"]["field_prefix"] = "zz_"
        b, _ = build(spec)
        self.assertNotEqual(a, b)
        self.assertEqual(diff_qsf.diff(a, b), [])

    def test_changed_choice_is_reported(self):
        spec = load(os.path.join(ROOT, "examples", "basic_en", "spec.json"))
        a, _ = build(spec)
        spec["blocks"][1]["items"][0]["choices"][0] = "Blue"
        b, _ = build(spec)
        self.assertTrue(any("reading_check" in d and "Choices" in d for d in diff_qsf.diff(a, b)))


class TestTemplate(unittest.TestCase):
    def test_bundled_template_is_neutral(self):
        tpl = load(TEMPLATE)
        text = json.dumps(tpl, ensure_ascii=False)
        self.assertFalse(any(ord(c) > 127 for c in text), "the template must contain no study text")
        self.assertEqual(tpl["SurveyEntry"]["SurveyID"], strip_template.NEUTRAL_SURVEY_ID)
        for e in tpl["SurveyElements"]:
            if e["Element"] == "SQ":
                self.assertIn(e["Payload"]["QuestionText"].split(" (")[0], ("Template question", "Timing", "Browser Meta Info"))
        self.assertEqual(errors(check_qsf.check(tpl)), [])

    def test_strip_removes_participant_text(self):
        src = load(os.path.join(ROOT, "examples", "arabic_rtl", "survey.qsf"))
        out, sources, _, _ = strip_template.strip([src])
        self.assertFalse(any(ord(c) > 127 for c in json.dumps(out, ensure_ascii=False)))
        self.assertEqual(errors(check_qsf.check(out)), [])
        self.assertEqual(len(sources), len({(e["Payload"]["QuestionType"], e["Payload"]["Selector"])
                                            for e in src["SurveyElements"] if e["Element"] == "SQ"}))


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------- new features
def fixture_template(path):
    """SYNTHETIC test fixture: the bundled template plus columns, form and dropdown questions
    made by changing the Selector of bundled payloads. It tests the builder's mechanics only.
    It is not a template for real use: real payloads come from a Qualtrics export (the real
    structure of these types was checked against public exports, see README)."""
    tpl = load(TEMPLATE)
    sq = {(e["Payload"]["QuestionType"], e["Payload"]["Selector"]): e for e in tpl["SurveyElements"] if e["Element"] == "SQ"}
    n = 100
    for base, qtype, sel, sub in ((("MC", "SAVR"), "MC", "SACOL", "TX"), (("MC", "MAVR"), "MC", "MACOL", "TX"),
                                  (("MC", "SAVR"), "MC", "DL", None), (("TE", "SL"), "TE", "FORM", None),
                                  (("DB", "TB"), "Meta", "Browser", None)):
        e = copy.deepcopy(sq[base])
        n += 1
        e["Payload"].update({"QuestionType": qtype, "Selector": sel, "QuestionID": "QID%d" % n, "DataExportTag": "fx%d" % n})
        if sub is None:
            e["Payload"].pop("SubSelector", None)
        if sel == "FORM":
            e["Payload"].update({"Choices": {"1": {"Display": "Field 1"}}, "ChoiceOrder": ["1"], "NextChoiceId": 2})
        if sel == "Browser":
            e["Payload"].update({"QuestionText": "Click to write the question text",
                                 "Choices": {str(i): {"Display": d, "TextEntry": 1} for i, d in enumerate(
                                     ["Browser", "Version", "Operating System", "Screen Resolution", "Flash Version",
                                      "Java Support", "User Agent"], 1)},
                                 "ChoiceOrder": None, "NextChoiceId": 8})
        e["PrimaryAttribute"] = "QID%d" % n
        tpl["SurveyElements"].append(e)
    with open(path, "w") as f:
        json.dump(tpl, f)
    return path


class TestNewFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.tpl = fixture_template(os.path.join(cls.dir.name, "fixture.qsf"))

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def spec(self):
        return {"spec_version": 1, "survey": {"name": "features", "language": "EN"}, "embedded_data": ["Arm"],
                "blocks": [
                    {"id": "a", "items": [
                        {"type": "single", "tag": "pet", "text": "Do you have a pet?", "required": True,
                         "choices": [{"text": "Yes", "id": 4}, {"text": "No", "id": 2}, {"text": "Not sure", "id": 9}],
                         "randomize_choices": True},
                        {"page_break": True},
                        {"type": "short_text", "tag": "pet_name", "text": "Its name?", "show_if": {"question": "pet", "choice": 4}},
                        {"type": "multi", "tag": "colors", "text": "Colors", "layout": "columns", "columns": 3,
                         "choices": ["Red", "Green", "Blue", "Black"],
                         "show_if": {"any": [{"question": "pet", "choice": 4}, {"field": "Arm", "equals": "B"}]}},
                        {"type": "single", "tag": "size", "text": "Size", "layout": "dropdown", "choices": ["S", "M", "L"]},
                        {"type": "form", "tag": "contact", "text": "Contact", "fields": ["Phone", "City"], "required": True},
                        {"type": "matrix", "tag": "m", "text": "Rate", "items": ["x", "y"], "randomize_choices": True,
                         "scale": [{"text": "Low", "id": 5}, {"text": "High", "id": 6}], "values": [0, 1]}]}],
                "flow": [{"set": {"Arm": "A"}},
                         {"if": {"device": "mobile"}, "then": [{"end": "default"}], "description": "No phones"},
                         {"block": "a"}]}

    def payload(self, qsf, tag):
        return next(e["Payload"] for e in qsf["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == tag)

    def build(self, spec):
        return build(spec, templates=(self.tpl,))

    def test_all_features_build_and_pass_checks(self):
        qsf, _ = self.build(self.spec())
        self.assertEqual(errors(check_qsf.check(qsf)), [])
        pet = self.payload(qsf, "pet")
        self.assertEqual(pet["Randomization"], {"Advanced": None, "TotalRandSubset": "", "Type": "All"})
        self.assertEqual(list(pet["Choices"]), ["4", "2", "9"])         # codes kept, display order kept
        self.assertEqual(pet["ChoiceOrder"], ["4", "2", "9"])
        self.assertEqual(pet["NextChoiceId"], 10)
        name = self.payload(qsf, "pet_name")
        self.assertFalse(name["DisplayLogic"]["inPage"])
        self.assertEqual(name["DisplayLogic"]["0"]["0"]["ChoiceLocator"], "q://%s/SelectableChoice/4" % pet["QuestionID"])
        colors = self.payload(qsf, "colors")
        self.assertEqual((colors["Selector"], colors["Configuration"]["NumColumns"]), ("MACOL", 3))
        self.assertEqual(colors["DisplayLogic"]["0"]["1"]["Conjuction"], "Or")
        self.assertEqual((self.payload(qsf, "size")["Selector"], self.payload(qsf, "size").get("SubSelector")), ("DL", None))
        contact = self.payload(qsf, "contact")
        self.assertEqual((contact["QuestionType"], contact["Selector"]), ("TE", "FORM"))
        self.assertEqual([c["Display"] for c in contact["Choices"].values()], ["Phone", "City"])
        m = self.payload(qsf, "m")
        self.assertEqual(m["RecodeValues"], {"5": "0", "6": "1"})
        self.assertIn("Randomization", m)
        fl = json.dumps(next(e for e in qsf["SurveyElements"] if e["Element"] == "FL"))
        self.assertIn('"LogicType": "DeviceType"', fl)

    def test_round_trip_with_new_features(self):
        qsf, _ = self.build(self.spec())
        back = qsf_to_spec.Converter(qsf).convert()
        again, _ = self.build(back)
        self.assertEqual(again, qsf)

    def test_not_required_validation_matches_real_exports(self):
        qsf, _ = self.build(self.spec())
        self.assertEqual(self.payload(qsf, "pet_name")["Validation"]["Settings"],
                         {"ForceResponse": "OFF", "ForceResponseType": "ON", "Type": "None"})

    def assertSpecError(self, spec, fragment):
        with self.assertRaises(build_qsf.SpecError) as cm:
            self.build(spec)
        self.assertIn(fragment, str(cm.exception))

    def test_request_response(self):
        s = self.spec()
        s["blocks"][0]["items"][2]["required"] = "request"
        qsf, _ = self.build(s)
        self.assertEqual(self.payload(qsf, "pet_name")["Validation"]["Settings"],
                         {"ForceResponse": "RequestResponse", "ForceResponseType": "RequestResponse", "Type": "None"})
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)

    def test_block_question_randomization(self):
        s = self.spec()
        s["blocks"].append({"id": "r", "randomize_questions": {"show": 2},
                            "items": [{"type": "text", "tag": "t%d" % i, "text": "x"} for i in range(3)]})
        s["blocks"].append({"id": "r2", "randomize_questions": True,
                            "items": [{"type": "text", "tag": "u%d" % i, "text": "x"} for i in range(2)]})
        s["flow"] += [{"block": "r"}, {"block": "r2"}]
        qsf, _ = self.build(s)
        bl = {b["ID"]: b for b in next(e for e in qsf["SurveyElements"] if e["Element"] == "BL")["Payload"].values()}
        r = next(b for b in bl.values() if b.get("Description") == "r")["Options"]
        r2 = next(b for b in bl.values() if b.get("Description") == "r2")["Options"]
        self.assertEqual((r["RandomizeQuestions"], r["Randomization"]),
                         ("RandomWithOnlyX", {"Advanced": {"TotalRandSubset": "2", "QuestionsPerPage": 0}}))
        self.assertEqual((r2["RandomizeQuestions"], r2["Randomization"]),
                         ("RandomWithXPerPage", {"Advanced": {"QuestionsPerPage": 0}}))
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        s["blocks"][-1]["items"].insert(1, {"page_break": True})
        self.assertSpecError(s, "cannot have page breaks")
        s["blocks"][-1]["randomize_questions"] = {"show": 9}
        del s["blocks"][-1]["items"][1]
        self.assertSpecError(s, "between 1 and 2")

    def test_rtl_wrapper_can_be_switched_off(self):
        s = self.spec()
        s["survey"].update({"language": "HE", "rtl_wrapper": False})
        qsf, _ = self.build(s)
        self.assertFalse(self.payload(qsf, "pet")["QuestionText"].startswith("<div"))
        back = qsf_to_spec.Converter(qsf).convert()
        self.assertIs(back["survey"]["rtl_wrapper"], False)
        again, _ = self.build(back)
        self.assertEqual(again, qsf)

    def test_slider_without_anchors(self):
        s = self.spec()
        s["blocks"][0]["items"].append({"type": "sliders", "tag": "sl", "text": "?", "anchors": []})
        qsf, _ = self.build(s)
        self.assertEqual(self.payload(qsf, "sl")["Labels"], [])
        del s["blocks"][0]["items"][-1]["anchors"]
        self.assertSpecError(s, "or [] for none")

    def test_text_validations_as_in_real_exports(self):
        s = self.spec()
        it = s["blocks"][0]["items"][2]
        cases = [({"email": True}, {"ContentType": "ValidEmail", "Type": "ContentType",
                                     "ValidNumber": {"Min": "", "Max": "", "NumDecimals": ""}}),
                 ({"number": {"min": 0, "max": 99, "decimals": 0}}, {"ContentType": "ValidNumber",
                                                                       "ValidNumber": {"Min": "0", "Max": "99", "NumDecimals": "0"}}),
                 ({"min_chars": 4}, {"Type": "MinChar", "MinChars": "4"})]
        for v, expect in cases:
            with self.subTest(v=v):
                it["validation"] = v
                qsf, _ = self.build(s)
                st = self.payload(qsf, "pet_name")["Validation"]["Settings"]
                for k, val in expect.items():
                    self.assertEqual(st[k], val)
                again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
                self.assertEqual(again, qsf)
        it["validation"] = {"email": True, "min_chars": 2}
        self.assertSpecError(s, "validation is one of")

    def test_timer_seconds_and_item_tags(self):
        s = self.spec()
        s["blocks"][0]["items"].append({"type": "timer", "tag": "tm", "min_seconds": 180})
        s["blocks"][0]["items"][-2]["item_tags"] = ["m_x", "m_y"]
        qsf, _ = self.build(s)
        self.assertEqual(self.payload(qsf, "tm")["Configuration"]["MinSeconds"], 180)
        self.assertEqual(self.payload(qsf, "m")["ChoiceDataExportTags"], {"1": "m_x", "2": "m_y"})
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        s["blocks"][0]["items"][-1]["max_seconds"] = 60
        self.assertSpecError(s, "cannot be more than")
        s["blocks"][0]["items"][-2]["item_tags"] = ["m_x"]
        self.assertSpecError(s, "one unique column name per item")

    def test_recoded_choice_values(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["values"] = [1, 0, 99]
        qsf, _ = self.build(s)
        self.assertEqual(self.payload(qsf, "pet")["RecodeValues"], {"4": "1", "2": "0", "9": "99"})
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        s["blocks"][0]["items"][0]["values"] = [1, 0]
        self.assertSpecError(s, "one whole number per choice")

    def test_advanced_choice_randomization(self):
        s = self.spec()
        item = s["blocks"][0]["items"][3]          # colors: Red Green Blue Black
        item["randomize_choices"] = {"fixed": [4]}
        qsf, _ = self.build(s)
        r = self.payload(qsf, "colors")["Randomization"]
        self.assertEqual(r["Advanced"]["FixedOrder"], ["{~Randomized~}"] * 3 + ["4"])
        self.assertEqual(r["Advanced"]["RandomizeAll"], ["1", "2", "3"])
        self.assertEqual((r["Type"], r["EvenPresentation"], r["TotalRandSubset"]), ("Advanced", False, ""))
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        item["randomize_choices"] = {"layout": [4, "*", "*", "*"]}
        qsf, _ = self.build(s)
        self.assertEqual(self.payload(qsf, "colors")["Randomization"]["Advanced"]["FixedOrder"][0], "4")
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        item["randomize_choices"] = {"layout": [4, "*"]}
        self.assertSpecError(s, "one entry per item")

    def test_advanced_question_randomization(self):
        s = self.spec()
        s["blocks"].append({"id": "r", "randomize_questions": {"layout": ["t2", "*", "*"]},
                            "items": [{"type": "text", "tag": "t%d" % i, "text": "x"} for i in range(3)]})
        s["flow"].append({"block": "r"})
        qsf, _ = self.build(s)
        bl = next(e for e in qsf["SurveyElements"] if e["Element"] == "BL")["Payload"]
        o = next(b for b in bl.values() if b.get("Description") == "r")["Options"]
        q = {t: self.payload(qsf, t)["QuestionID"] for t in ("t0", "t1", "t2")}
        self.assertEqual(o["RandomizeQuestions"], "Advanced")
        self.assertEqual(o["Randomization"]["Advanced"]["FixedOrder"], [q["t2"], "{~Randomized~}", "{~Randomized~}"])
        self.assertEqual(o["Randomization"]["Advanced"]["RandomizeAll"], [q["t0"], q["t1"]])
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)

    def test_not_equals_and_browser_info(self):
        s = self.spec()
        s["flow"].append({"if": {"field": "Arm", "not_equals": "A"}, "then": [{"end": "default"}]})
        s["blocks"][0]["items"].append({"type": "browser_info", "tag": "browser"})
        qsf, _ = self.build(s)
        self.assertIn('"Operator": "NotEqualTo"', json.dumps(qsf))
        b = self.payload(qsf, "browser")
        self.assertEqual((b["QuestionType"], b["Selector"]), ("Meta", "Browser"))
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)

    def test_review_findings(self):
        # All items shuffled through advanced randomization converts and rebuilds.
        lay = qsf_to_spec.Converter.advanced_layout(
            {"FixedOrder": ["{~Randomized~}"] * 3, "RandomizeAll": ["1", "2", "3"]}, ["1", "2", "3"], "x", name=int)
        self.assertEqual(lay, {"layout": ["*", "*", "*"]})
        s = self.spec()
        s["blocks"][0]["items"][3]["randomize_choices"] = {"layout": ["*", "*", "*", "*"]}
        qsf, _ = self.build(s)
        again, _ = self.build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)
        # Even presentation on advanced choice randomization is not silently dropped.
        p = self.payload(qsf, "colors")
        p["Randomization"]["EvenPresentation"] = True
        with self.assertRaises(qsf_to_spec.ConvertError):
            qsf_to_spec.Converter(qsf).convert()
        # Empty objects in place of empty lists are accepted on blocks.
        s2 = self.spec()
        s2["blocks"].append({"id": "r", "randomize_questions": {"fixed": ["t0"]},
                             "items": [{"type": "text", "tag": "t%d" % i, "text": "x"} for i in range(3)]})
        s2["flow"].append({"block": "r"})
        q2, _ = self.build(s2)
        bl = next(e for e in q2["SurveyElements"] if e["Element"] == "BL")["Payload"]
        adv = next(b for b in bl.values() if b.get("Description") == "r")["Options"]["Randomization"]["Advanced"]
        adv["RandomSubSet"], adv["Undisplayed"] = {}, {}
        qsf_to_spec.Converter(q2).convert()
        # diff ignores question numbering inside advanced block randomization.
        renumbered, _ = self.build(qsf_to_spec.Converter(q2).convert())
        self.assertEqual([d for d in diff_qsf.diff(q2, renumbered) if "blocks" in d], [])
        # browser_info refuses text it would ignore.
        s3 = self.spec()
        s3["blocks"][0]["items"].append({"type": "browser_info", "tag": "b", "text": "Device info"})
        self.assertSpecError(s3, "browser_info takes no")

    def test_show_if_same_page_is_refused(self):
        s = self.spec()
        del s["blocks"][0]["items"][1]          # remove the page break
        self.assertSpecError(s, "same page")

    def test_show_if_on_later_question_is_refused(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["show_if"] = {"question": "size", "choice": 1}
        self.assertSpecError(s, "is shown after")

    def test_show_if_follows_flow_order_not_spec_order(self):
        # Block "b" comes later in the spec but is shown first in the flow.
        s = self.spec()
        s["blocks"].append({"id": "b", "items": [{"type": "single", "tag": "early", "text": "?", "choices": ["x", "y"]}]})
        s["blocks"][0]["items"][2]["show_if"] = {"question": "early", "choice": 1}
        s["flow"].insert(1, {"block": "b"})
        qsf, _ = self.build(s)
        self.assertEqual(errors(check_qsf.check(qsf)), [])

    def test_randomize_on_text_entry_is_refused(self):
        s = self.spec()
        s["blocks"][0]["items"][2]["randomize_choices"] = True
        self.assertSpecError(s, "randomize_choices is available for")

    def test_mixed_choice_ids_are_refused(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["choices"][2] = "Not sure"
        self.assertSpecError(s, "every choice has an 'id'")

    def test_duplicate_choice_ids_are_refused(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["choices"][2]["id"] = 4
        self.assertSpecError(s, "duplicate choice id")

    def test_columns_need_a_count(self):
        s = self.spec()
        del s["blocks"][0]["items"][3]["columns"]
        self.assertSpecError(s, "'columns'")

    def test_only_mobile_device_condition(self):
        s = self.spec()
        s["flow"][1]["if"] = {"device": "desktop"}
        self.assertSpecError(s, "device condition")

    def test_checker_catches_broken_display_logic(self):
        qsf, _ = self.build(self.spec())
        p = self.payload(qsf, "pet_name")
        p["DisplayLogic"]["0"]["0"]["ChoiceLocator"] = p["DisplayLogic"]["0"]["0"]["ChoiceLocator"][:-1] + "7"
        self.assertTrue(any("display logic" in m and "no choice 7" in m for m in errors(check_qsf.check(qsf))))
        q2, _ = self.build(self.spec())
        s = json.dumps(q2).replace('"Conjuction"', '"Conjunction"')
        self.assertTrue(any("Conjuction" in m for m in errors(check_qsf.check(json.loads(s)))))


class TestExclusive(unittest.TestCase):
    def spec(self):
        return {"spec_version": 1, "survey": {"name": "x", "language": "EN"}, "embedded_data": [],
                "blocks": [{"id": "a", "items": [{"type": "multi", "tag": "ev", "text": "Which happened?",
                            "choices": ["A fight", "A party", {"text": "None of these", "exclusive": True}]}]}],
                "flow": [{"block": "a"}]}

    def test_exclusive_choice_as_in_real_exports(self):
        qsf, _ = build(self.spec())
        p = next(e["Payload"] for e in qsf["SurveyElements"] if e["Element"] == "SQ")
        self.assertIs(p["Choices"]["3"]["ExclusiveAnswer"], True)
        self.assertNotIn("ExclusiveAnswer", p["Choices"]["1"])
        again, _ = build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)

    def test_exclusive_only_on_multi(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["type"] = "single"
        with self.assertRaises(build_qsf.SpecError) as cm:
            build(s)
        self.assertIn("only for multi choices", str(cm.exception))


class TestConversionOfRealWorldQuirks(unittest.TestCase):
    """Situations seen in real exports, reproduced on the English example."""

    def setUp(self):
        self.qsf = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))

    def sq(self, tag):
        return next(e["Payload"] for e in self.qsf["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == tag)

    def test_entities_force_html_format(self):
        self.sq("age")["QuestionText"] = "How old are you?&nbsp;"
        spec = qsf_to_spec.Converter(self.qsf).convert()
        item = next(i for b in spec["blocks"] for i in b["items"] if i.get("tag") == "age")
        self.assertEqual(item.get("format"), "html")
        rebuilt, _ = build(spec)
        self.assertEqual(diff_qsf.diff(self.qsf, rebuilt), [])

    def test_duplicate_tags_are_renamed(self):
        self.sq("languages")["DataExportTag"] = "gender"
        spec = qsf_to_spec.Converter(self.qsf).convert()
        tags = [i["tag"] for b in spec["blocks"] for i in b["items"] if "tag" in i]
        self.assertIn("gender_2", tags)
        self.assertTrue(any("used twice" in n for n in spec["notes"]))

    def test_dead_block_is_dropped(self):
        fl = next(e for e in self.qsf["SurveyElements"] if e["Element"] == "FL")["Payload"]
        bl = next(e for e in self.qsf["SurveyElements"] if e["Element"] == "BL")["Payload"]
        dead = next(b["ID"] for b in bl.values() if b.get("Description") == "Debrief")
        fl["Flow"] = [n for n in fl["Flow"] if n.get("ID") != dead]
        spec = qsf_to_spec.Converter(self.qsf).convert()
        self.assertNotIn("debrief", [b["id"] for b in spec["blocks"]])
        self.assertTrue(any("not in the survey flow" in n for n in spec["notes"]))

    def test_javascript_needs_explicit_flag(self):
        self.sq("age")["QuestionJS"] = "Qualtrics.SurveyEngine.addOnload(function(){});"
        with self.assertRaises(qsf_to_spec.ConvertError):
            qsf_to_spec.Converter(self.qsf).convert()
        spec = qsf_to_spec.Converter(self.qsf, drop_js=True).convert()
        self.assertTrue(any("JavaScript removed from age" in n for n in spec["notes"]))

    def test_diff_ignores_export_noise(self):
        other = copy.deepcopy(self.qsf)
        p = next(e["Payload"] for e in other["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "gender")
        p["ChoiceOrder"] = [int(x) for x in p["ChoiceOrder"]]
        p.pop("DataVisibility", None)
        p["QuestionText_Unsafe"] = p["QuestionText"]
        self.assertEqual(diff_qsf.diff(self.qsf, other), [])


class TestLoops(unittest.TestCase):
    def spec(self):
        return {"spec_version": 1, "survey": {"name": "loops", "language": "EN"}, "embedded_data": [],
                "blocks": [
                    {"id": "stim", "label": "Stimuli", "loop": {"rows": [["apple", "red"], ["pear", "green"], ["plum", "purple"]],
                                                               "random_subset": 1},
                     "items": [{"type": "single", "tag": "like", "text": "Do you like the {{loop:2}} {{loop:1}}?",
                                "choices": ["Yes", "No"]}]},
                    {"id": "after", "items": [{"type": "text", "tag": "bye", "text": "Thanks"}]},
                    {"id": "extra", "items": [{"type": "text", "tag": "extra", "text": "About apples"}]}],
                "flow": [{"block": "stim"},
                         {"if": {"question": "like", "displayed_in_row": 1}, "then": [{"block": "extra"}]},
                         {"block": "after"}]}

    def test_loop_builds_like_a_real_export(self):
        qsf, _ = build(self.spec())
        self.assertEqual(errors(check_qsf.check(qsf)), [])
        bl = next(e for e in qsf["SurveyElements"] if e["Element"] == "BL")["Payload"]
        stim = next(b for b in bl.values() if b.get("Description") == "Stimuli")
        self.assertEqual(stim["Options"]["Looping"], "Static")
        self.assertEqual(stim["Options"]["LoopingOptions"],
                         {"Static": {"1": {"1": "apple", "2": "red"}, "2": {"1": "pear", "2": "green"},
                                     "3": {"1": "plum", "2": "purple"}},
                          "Randomization": "Subset", "TotalRandSubset": "1"})
        like = next(e["Payload"] for e in qsf["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "like")
        self.assertIn("${lm://Field/2} ${lm://Field/1}", like["QuestionText"])
        fl = json.dumps(next(e for e in qsf["SurveyElements"] if e["Element"] == "FL"))
        self.assertIn('"LoopAndMergeLoops": "%s,1"' % stim["ID"], fl)
        self.assertIn('"LeftOperand": "q://1_%s/QuestionDisplayed"' % like["QuestionID"], fl)

    def test_loop_round_trip(self):
        qsf, _ = build(self.spec())
        again, _ = build(qsf_to_spec.Converter(qsf).convert())
        self.assertEqual(again, qsf)

    def test_loop_without_subset(self):
        s = self.spec()
        del s["blocks"][0]["loop"]["random_subset"]
        qsf, _ = build(s)
        self.assertIn('"Randomization": "None"', json.dumps(qsf))

    def assertSpecError(self, spec, fragment):
        with self.assertRaises(build_qsf.SpecError) as cm:
            build(spec)
        self.assertIn(fragment, str(cm.exception))

    def test_loop_pipe_outside_loop(self):
        s = self.spec()
        s["blocks"][1]["items"][0]["text"] = "{{loop:1}}"
        self.assertSpecError(s, "only allowed in a block with a 'loop'")

    def test_loop_pipe_out_of_range(self):
        s = self.spec()
        s["blocks"][0]["items"][0]["text"] = "{{loop:3}}"
        self.assertSpecError(s, "fields 1 to 2")

    def test_uneven_rows(self):
        s = self.spec()
        s["blocks"][0]["loop"]["rows"][1].append("x")
        self.assertSpecError(s, "same number of fields")

    def test_choice_condition_on_looped_question_is_refused(self):
        s = self.spec()
        s["flow"][1]["if"] = {"question": "like", "choice": 1}
        self.assertSpecError(s, "inside a loop")

    def test_row_out_of_range(self):
        s = self.spec()
        s["flow"][1]["if"]["displayed_in_row"] = 4
        self.assertSpecError(s, "between 1 and 3")

    def test_checker_catches_loop_pipe_outside_loop(self):
        qsf, _ = build(self.spec())
        sq = next(e for e in qsf["SurveyElements"] if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "bye")
        sq["Payload"]["QuestionText"] += " ${lm://Field/1}"
        self.assertTrue(any("not in a loop block" in m for m in errors(check_qsf.check(qsf))))


class TestProfile(unittest.TestCase):
    def test_example_is_convertible(self):
        import profile_qsf
        r = profile_qsf.profile(load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf")))
        self.assertEqual((dict(r["groups"]), r["fatal"]), ({}, None))
        self.assertEqual(r["questions"], 15)

    def test_reports_every_problem_not_just_the_first(self):
        import profile_qsf
        qsf = load(os.path.join(ROOT, "examples", "basic_en", "survey.qsf"))
        for e in qsf["SurveyElements"]:
            if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] in ("age", "gender", "consent"):
                e["Payload"]["QuestionJS"] = "/* code */"
        r = profile_qsf.profile(qsf)
        self.assertEqual(sum(len(v) for v in r["groups"].values()), 3)
        self.assertEqual(dict(profile_qsf.profile(qsf, drop_js=True)["groups"]), {})
