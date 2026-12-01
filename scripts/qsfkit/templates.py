"""Loading template exports and handing out clean copies of their question payloads."""
import copy
import json

from .common import STRIP_KEYS, fail

class Templates:
    def __init__(self, paths):
        if not paths:
            fail("", "no template export given. Ask the user for a .qsf exported from Qualtrics "
                     "(see templates/README.md).")
        self.paths, self.exports = paths, []
        for p in paths:
            try:
                with open(p, encoding="utf-8") as f:
                    self.exports.append(json.load(f))
            except (OSError, json.JSONDecodeError) as e:
                fail("", "cannot read template %s: %s" % (p, e))
        self.base = self.exports[0]
        if "SurveyEntry" not in self.base or "SurveyElements" not in self.base:
            fail("", "%s is not a Qualtrics export (no SurveyEntry/SurveyElements)" % paths[0])
        self.questions = {}  # (type, selector, subselector) -> (path, payload)
        for path, d in zip(paths, self.exports):
            for e in d.get("SurveyElements", []):
                if e.get("Element") == "SQ":
                    p = e["Payload"]
                    k = (p.get("QuestionType"), p.get("Selector"), p.get("SubSelector"))
                    self.questions.setdefault(k, (path, p))
        self.used = {}  # key -> (path, qid, removed keys)

    def element(self, kind):
        for e in self.base["SurveyElements"]:
            if e.get("Element") == kind:
                return e
        fail("", "template %s has no %s element; export a complete survey from Qualtrics" % (self.paths[0], kind))

    def question(self, key, where):
        if key not in self.questions:
            have = ", ".join(sorted("/".join(x for x in k if x) for k in self.questions)) or "none"
            fail(where, "the template has no %s question. Add one question of that type to the template "
                        "survey in Qualtrics, export it again, and pass it with --template. "
                        "Types in the template: %s" % ("/".join(x for x in key if x), have))
        path, p = self.questions[key]
        q = copy.deepcopy(p)
        removed = [k for k in STRIP_KEYS if q.pop(k, None) is not None]
        if isinstance(q.get("DefaultChoices"), (dict, list)):
            q["DefaultChoices"] = False
            removed.append("DefaultChoices(values)")
        self.used.setdefault(key, (path, p.get("QuestionID"), removed))
        return q
