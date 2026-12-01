"""Question payloads: one fill_<type> method per spec type, choices, validation, randomization."""
from .common import (ANSWERABLE, LAYOUTS, RANDOMIZABLE, RANDOMIZE_ALL, TAG_RE, TYPES, fail)


class QuestionsMixin:
    """Methods of Builder that turn one spec item into one question payload."""

    def new_question(self, it, where):
        t, tag = it["type"], it["tag"]
        key = TYPES[t]
        if "layout" in it:
            if (t, it["layout"]) not in LAYOUTS:
                fail(where, "layout %r is not available for %s" % (it["layout"], t))
            key = (TYPES[t][0],) + LAYOUTS[(t, it["layout"])]
        p = self.tpl.question(key, where)
        p["QuestionID"] = self.tx.qids[tag]
        p["DataExportTag"] = tag
        p["QuestionDescription"] = tag
        if t == "timer":
            text = "Timing"
        elif t == "browser_info":
            text = p.get("QuestionText", "")     # never shown; keep the template's text
        else:
            text = self.tx.render(it.get("text", ""), where + " text", it.get("format", "text"), wrap=True)
        p["QuestionText"] = text
        if "QuestionText_Unsafe" in p:
            p["QuestionText_Unsafe"] = text
        p["Language"] = []
        unknown = set(it) - {"type", "tag", "text", "format", "required", "choices", "items", "anchors",
                             "min", "max", "scale", "values", "layout", "validation", "note",
                             "randomize_choices", "show_if", "columns", "fields", "item_tags",
                             "min_seconds", "max_seconds"}
        if unknown:
            fail(where, "unknown key(s) %s" % sorted(unknown))
        if t == "browser_info" and set(it) - {"type", "tag", "show_if", "note"}:
            fail(where, "browser_info takes no %s: it has no visible content" %
                 sorted(set(it) - {"type", "tag", "show_if", "note"}))
        if t in ANSWERABLE:
            p.setdefault("Validation", {})
            # Forced response on or off, as Qualtrics exports it. "Type" follows the template:
            # most types export "None", a text form exports null. Other template keys (such
            # as MinChoices) belong to the template question and are not copied.
            tpl_type = (p["Validation"].get("Settings") or {}).get("Type", "None")
            force, ftype = self.force(it, where)
            p["Validation"]["Settings"] = {"ForceResponse": force, "ForceResponseType": ftype,
                                           "Type": tpl_type if tpl_type in (None, "None") else "None"}
        elif "required" in it:
            fail(where, "'required' does not apply to %s" % t)
        getattr(self, "fill_" + t, lambda *a: None)(p, it, where)
        if it.get("layout") == "columns":
            n = it.get("columns")
            if not isinstance(n, int) or n < 1:
                fail(where, "layout 'columns' needs 'columns': number of columns")
            p.setdefault("Configuration", {})["NumColumns"] = n
        elif "columns" in it:
            fail(where, "'columns' needs 'layout': 'columns'")
        if it.get("randomize_choices"):
            if t not in RANDOMIZABLE:
                fail(where, "randomize_choices is available for %s" % sorted(RANDOMIZABLE))
            rc = it["randomize_choices"]
            if rc is True:
                p["Randomization"] = dict(RANDOMIZE_ALL)
            else:
                p["Randomization"] = self.advanced_choice_order(p, rc, where)
        if "show_if" in it:
            # Built after the flow, because "earlier" means earlier in the flow.
            self.pending_logic.append((p, it["show_if"], where + " show_if", self.cur_page))
        ids = [int(k) for k in (p.get("Choices") or {}) if str(k).isdigit()]
        if ids and isinstance(p.get("NextChoiceId"), int) and p["NextChoiceId"] <= max(ids):
            # Qualtrics keeps NextChoiceId above every choice id; some templates do not.
            p["NextChoiceId"] = max(ids) + 1
        if it.get("note"):
            self.notes.append("%s: %s" % (tag, it["note"]))
        self.questions.append(p)
        self.by_tag[tag] = p
        return p

    @staticmethod
    def force(it, where):
        """required: true (force response), "request" (ask once, then allow skipping) or false.
        The pairs are written exactly as real exports write them."""
        r = it.get("required", False)
        if r is True:
            return "ON", "ON"
        if r == "request":
            return "RequestResponse", "RequestResponse"
        if r is False:
            return "OFF", "ON"
        fail(where, "'required' is true, false or \"request\"")

    @staticmethod
    def read_layout(r, ids, where, what):
        """Qualtrics' advanced randomization, as a display layout over ids.
        {"fixed": [ids]}: those stay in their own place, the others are shuffled among the
        remaining places. {"layout": [id or "*", ...]}: the display order, where each "*"
        is a place for one of the ids not named, drawn at random."""
        if not isinstance(r, dict) or len(r) != 1 or next(iter(r)) not in ("fixed", "layout") \
                or not isinstance(next(iter(r.values())), list):
            fail(where, "use true, {\"fixed\": [%s]} or {\"layout\": [%s or \"*\"]}" % (what, what))
        if "fixed" in r:
            fixed = [str(x) for x in r["fixed"]]
            bad = [x for x in fixed if x not in ids]
            if bad or not fixed or len(set(fixed)) != len(fixed) or len(fixed) == len(ids):
                fail(where, "'fixed' must list some (not all) %s; unknown: %s" % (what, bad))
            return [x if x in fixed else "*" for x in ids]
        layout = [str(x) for x in r["layout"]]
        named = [x for x in layout if x != "*"]
        bad = [x for x in named if x not in ids]
        if bad or len(set(named)) != len(named) or len(layout) != len(ids):
            fail(where, "'layout' needs one entry per item: each %s once, or \"*\" for a shuffled one; "
                        "unknown: %s" % (what, bad))
        return layout

    @staticmethod
    def advanced(layout, ids, to_id):
        """FixedOrder / RandomizeAll as real exports write them."""
        named = {x for x in layout if x != "*"}
        return {"FixedOrder": [to_id(x) if x != "*" else "{~Randomized~}" for x in layout],
                "RandomizeAll": [to_id(x) for x in ids if x not in named],
                "RandomSubSet": [], "Undisplayed": [], "TotalRandSubset": 0}

    def advanced_choice_order(self, p, rc, where):
        order = [str(c) for c in p["ChoiceOrder"]]
        layout = self.read_layout(rc, order, where, "choice codes")
        return {"Type": "Advanced", "Advanced": self.advanced(layout, order, str),
                "EvenPresentation": False, "TotalRandSubset": ""}

    def _choices(self, raw, where, allow_other=False, allow_exclusive=False):
        """Return {id: {"Display": ...}} in display order.

        Ids are the codes Qualtrics writes to the data file. By default they are 1..n
        in order. A choice written as {"text": ..., "id": n} keeps code n, which is
        how an edited survey keeps its old codes; then every choice needs an id."""
        if not isinstance(raw, list) or not raw:
            fail(where, "needs a non-empty list")
        objs = [c if isinstance(c, dict) and ("text" in c or "other_text" in c or "id" in c or "exclusive" in c) else None
                for c in raw]
        with_id = [o is not None and "id" in o for o in objs]
        if any(with_id) and not all(with_id):
            fail(where, "either every choice has an 'id' or none has")
        out = {}
        for i, c in enumerate(raw, 1):
            o = objs[i - 1]
            if o is not None:
                extra = set(o) - {"text", "other_text", "id", "exclusive"}
                if extra:
                    fail(where, "unknown key(s) %s in choice %d" % (sorted(extra), i))
                d = {"Display": self.tx.render(o.get("text", ""), "%s choice %d" % (where, i))}
                if o.get("other_text"):
                    if not allow_other:
                        fail(where, "other_text is only for single and multi choices")
                    d["TextEntry"] = "true"
                if o.get("exclusive"):
                    if not allow_exclusive:
                        fail(where, "'exclusive' is only for multi choices and matrix scale points")
                    # Selecting this choice clears the others ("None of these").
                    # Boolean true, as in real exports (unlike TextEntry, a string).
                    d["ExclusiveAnswer"] = True
                cid = o.get("id", i)
                # Real exports use 1, 2, ... but some (made through the API) start at 0.
                if not isinstance(cid, int) or isinstance(cid, bool) or cid < 0:
                    fail(where, "choice %d: 'id' must be a whole number, 0 or more" % i)
            else:
                d = {"Display": self.tx.render(c, "%s choice %d" % (where, i))}
                cid = i
            if str(cid) in out:
                fail(where, "duplicate choice id %d" % cid)
            out[str(cid)] = d
        return out

    @staticmethod
    def _set_choices(p, ch, key="Choices", order="ChoiceOrder", nxt="NextChoiceId"):
        p[key] = ch
        p[order] = list(ch)
        p[nxt] = max(int(k) for k in ch) + 1

    def fill_text(self, p, it, where):
        p["ChoiceOrder"] = []

    def fill_short_text(self, p, it, where):
        """Text validation, written exactly as real exports write it:
        {"number": {"min": .., "max": .., "decimals": ..}}, {"email": true} or {"min_chars": n}."""
        v = it.get("validation")
        if not v:
            return
        if not isinstance(v, dict) or len(v) != 1 or next(iter(v)) not in ("number", "email", "min_chars"):
            fail(where, "validation is one of {\"number\": {...}}, {\"email\": true}, {\"min_chars\": n}")
        force, ftype = self.force(it, where)
        kind, val = next(iter(v.items()))
        if kind == "min_chars":
            if not isinstance(val, int) or val < 1:
                fail(where, "min_chars must be a whole number, 1 or more")
            p["Validation"]["Settings"] = {"ForceResponse": force, "ForceResponseType": ftype,
                                           "Type": "MinChar", "MinChars": str(val)}
            return
        # Content-type validations carry the same companion keys in every real export.
        s = {"ForceResponse": force, "ForceResponseType": ftype, "Type": "ContentType",
             "ContentType": "ValidNumber" if kind == "number" else "ValidEmail",
             "ValidDateType": "DateWithFormat", "ValidPhoneType": "ValidUSPhone", "ValidZipType": "ValidUSZip",
             "ValidNumber": {}}
        if kind == "email":
            if val is not True:
                fail(where, "email validation is {\"email\": true}")
            s["ValidNumber"] = {"Min": "", "Max": "", "NumDecimals": ""}
        else:
            if not isinstance(val, dict) or set(val) - {"min", "max", "decimals"}:
                fail(where, "number validation is {\"min\": .., \"max\": .., \"decimals\": ..} (each optional)")
            for k, q in (("min", "Min"), ("max", "Max"), ("decimals", "NumDecimals")):
                if k in val:
                    if not isinstance(val[k], (int, float)) or isinstance(val[k], bool):
                        fail(where, "%s must be a number" % k)
                    s["ValidNumber"][q] = str(val[k])
        p["Validation"]["Settings"] = s

    def fill_timer(self, p, it, where):
        # "Enable submit after" (MinSeconds) and "auto-advance after" (MaxSeconds), as in
        # real exports. 0 or absent means off.
        conf = p.setdefault("Configuration", {})
        for k, q in (("min_seconds", "MinSeconds"), ("max_seconds", "MaxSeconds")):
            if k in it:
                v = it[k]
                if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                    fail(where, "%s must be a whole number of seconds" % k)
                conf[q] = v
        mn, mx = int(conf.get("MinSeconds") or 0), int(conf.get("MaxSeconds") or 0)
        if mn and mx and mn > mx:
            fail(where, "min_seconds cannot be more than max_seconds")

    def fill_single(self, p, it, where):
        self._set_choices(p, self._choices(it.get("choices"), where + " choices", allow_other=True,
                                           allow_exclusive=it["type"] == "multi"))
        vals = it.get("values")
        if vals is not None:
            if (not isinstance(vals, list) or len(vals) != len(p["ChoiceOrder"])
                    or not all(isinstance(x, int) and not isinstance(x, bool) for x in vals)):
                fail(where, "'values' must give one whole number per choice")
            # The value written to the data file for each choice, keyed by choice code,
            # as real exports write it.
            p["RecodeValues"] = {c: str(v) for c, v in zip(p["ChoiceOrder"], vals)}

    fill_multi = fill_single

    def fill_form(self, p, it, where):
        # A form is one question with a labelled text box per field.
        self._set_choices(p, self._choices(it.get("fields"), where + " fields"))

    def fill_sliders(self, p, it, where):
        items = it.get("items") or [""]
        self._set_choices(p, self._choices(items, where + " items"))
        anchors = it.get("anchors")
        if anchors == []:
            p["Labels"] = []        # no anchor labels, written as in real exports
        elif not isinstance(anchors, list) or len(anchors) != 2:
            fail(where, "sliders need 'anchors': [low label, high label], or [] for none "
                        "(use [[TODO: ...]] if the source does not give them)")
        else:
            p["Labels"] = {"1": {"Display": self.tx.render(anchors[0], where + " low anchor")},
                           "2": {"Display": self.tx.render(anchors[1], where + " high anchor")}}
        conf = p.setdefault("Configuration", {})
        # 0 to 100 unless the spec says otherwise, so the range never depends on whichever
        # slider happened to be in the template.
        for k, q, default in (("min", "CSSliderMin", 0), ("max", "CSSliderMax", 100)):
            v = it.get(k, default)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                fail(where, "%s must be a number" % k)
            conf[q] = v
        if conf.get("CSSliderMin", 0) >= conf.get("CSSliderMax", 100):
            fail(where, "min must be below max")

    def fill_matrix(self, p, it, where):
        scale = it.get("scale")
        if not isinstance(scale, list) or len(scale) < 2:
            fail(where, "matrix needs a 'scale' list of at least two labels")
        self._set_choices(p, self._choices(it.get("items"), where + " items"))
        # Real exports often mark matrix scale points ExclusiveAnswer; kept when converting.
        ans = self._choices(scale, where + " scale", allow_exclusive=True)
        self._set_choices(p, ans, "Answers", "AnswerOrder", "NextAnswerId")
        tags = it.get("item_tags")
        if tags is None:
            p["ChoiceDataExportTags"] = False
        else:
            # A data column name per row, as real exports write it ({row id: name}).
            if (not isinstance(tags, list) or len(tags) != len(p["ChoiceOrder"])
                    or not all(isinstance(x, str) and TAG_RE.match(x) for x in tags) or len(set(tags)) != len(tags)):
                fail(where, "'item_tags' needs one unique column name per item")
            p["ChoiceDataExportTags"] = dict(zip(p["ChoiceOrder"], tags))
        vals = it.get("values")
        if vals is not None:
            if not isinstance(vals, list) or len(vals) != len(scale) or not all(isinstance(x, (int, float)) for x in vals):
                fail(where, "'values' must give one number per scale point")
            # RecodeValues maps answer id -> exported value (as strings, like Qualtrics).
            p["RecodeValues"] = {a: str(v) for a, v in zip(ans, vals)}
