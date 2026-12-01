"""Survey flow: embedded data, conditions, branches, display logic, randomizers, end of survey."""
import re

from .common import PAGE_BREAK, fail


class FlowMixin:
    """Methods of Builder that build the flow and every logic object."""

    def embedded(self, pairs):
        out = []
        for k, v in pairs:
            d = {"Description": k, "Type": "Custom", "Field": k, "VariableType": "String",
                 "DataVisibility": [], "AnalyzeText": False}
            if v is not None:
                d["Value"] = v
            out.append(d)
        return {"Type": "EmbeddedData", "FlowID": self.next_fid(), "EmbeddedData": out}

    def condition(self, c, where):
        if not isinstance(c, dict):
            fail(where, "a condition must be an object")
        if "question" in c:
            tag = c["question"]
            if tag not in self.by_tag:
                if tag in self.kind:
                    fail(where, "condition refers to %r, which comes later in the spec; display logic can only "
                                "depend on earlier questions" % tag)
                fail(where, "condition refers to unknown question %r" % tag)
            p = self.by_tag[tag]
            loop = self.loops.get(self.block_of[tag])
            if "displayed_in_row" in c or loop:
                if self.in_display_logic:
                    fail(where, "conditions on looped questions are only supported in flow branches")
                return self.loop_condition(c, tag, p, loop, where)
            if self.kind[tag] not in ("single", "multi"):
                fail(where, "branch conditions on questions need a single or multi question (%r is %s)" % (tag, self.kind[tag]))
            choice = c.get("choice")
            if isinstance(choice, str):
                # Match by the visible text of the default variant.
                matches = [k for k, v in p["Choices"].items() if re.sub(r"<[^>]+>", "", v["Display"]).strip() == choice.strip()]
                if len(matches) != 1:
                    fail(where, "choice text %r matches %d choices of %s; use the choice number" % (choice, len(matches), tag))
                choice = int(matches[0])
            if not isinstance(choice, int) or str(choice) not in p["Choices"]:
                fail(where, "%s has no choice %r (choices are numbered from 1)" % (tag, c.get("choice")))
            op = {"selected": "Selected", "not_selected": "NotSelected"}.get(c.get("op", "selected"))
            if not op:
                fail(where, "op must be 'selected' or 'not_selected'")
            qid = p["QuestionID"]
            loc = "q://%s/SelectableChoice/%d" % (qid, choice)
            extra = set(c) - {"question", "choice", "op"}
            if extra:
                fail(where, "unknown key(s) %s" % sorted(extra))
            return {"LogicType": "Question", "QuestionID": qid, "QuestionIsInLoop": "no", "ChoiceLocator": loc,
                    "Operator": op, "QuestionIDFromLocator": qid, "LeftOperand": loc, "Type": "Expression",
                    "Description": "If %s choice %d is %s" % (tag, choice, "selected" if op == "Selected" else "not selected")}
        if "field" in c:
            f = c["field"]
            if f not in self.tx.fields:
                fail(where, "condition tests field %r, which is not declared in embedded_data" % f)
            if set(c) not in ({"field", "equals"}, {"field", "not_equals"}):
                fail(where, "a field condition is {\"field\": name, \"equals\": value} or "
                            "{\"field\": name, \"not_equals\": value}")
            eq = "equals" in c
            val = c["equals" if eq else "not_equals"]
            return {"LogicType": "EmbeddedField", "LeftOperand": f, "Operator": "EqualTo" if eq else "NotEqualTo",
                    "RightOperand": str(val), "_HiddenExpression": False, "Type": "Expression",
                    "Description": "If %s is %s%s" % (f, "" if eq else "not ", val)}
        if "device" in c:
            # Only "mobile" has been seen in real exports (used to screen out phones).
            if set(c) != {"device"} or c["device"] != "mobile":
                fail(where, "a device condition is {\"device\": \"mobile\"}")
            return {"LogicType": "DeviceType", "LeftOperand": "mobile", "Operator": "Is", "Type": "Expression",
                    "Description": "If device type is mobile"}
        fail(where, "a condition needs 'question', 'field' or 'device' (or 'any'/'all' at the top)")

    def loop_condition(self, c, tag, p, loop, where):
        """'Was this question displayed in loop row N?' This is how a survey learns which
        row a random_subset loop showed. The structure is copied from real exports."""
        if not loop:
            fail(where, "displayed_in_row needs a question inside a loop block")
        if set(c) != {"question", "displayed_in_row"}:
            fail(where, "%r is inside a loop. Conditions on looped questions are only "
                        "{\"question\": %r, \"displayed_in_row\": N}" % (tag, tag))
        row = c["displayed_in_row"]
        if not isinstance(row, int) or not 1 <= row <= len(loop["rows"]):
            fail(where, "displayed_in_row must be between 1 and %d" % len(loop["rows"]))
        qid = p["QuestionID"]
        return {"LogicType": "Question", "QuestionID": qid, "QuestionIsInLoop": "yes",
                "LoopAndMergeLoops": "%s,%d" % (self.block_ids[self.block_of[tag]], row), "LoopTarget": "none",
                "ChoiceLocator": "q://%s/DisplayableQuestion/1" % qid, "Operator": "Displayed",
                "QuestionIDFromLocator": qid, "LeftOperand": "q://%d_%s/QuestionDisplayed" % (row, qid),
                "Type": "Expression", "Description": "If %s was displayed in loop row %d" % (tag, row)}

    def branch_logic(self, cond, where):
        if isinstance(cond, dict) and ("any" in cond or "all" in cond):
            if len(cond) != 1:
                fail(where, "use either 'any' or 'all', alone")
            conj, parts = ("Or", cond["any"]) if "any" in cond else ("And", cond["all"])
            if not isinstance(parts, list) or not parts:
                fail(where, "'any'/'all' needs a non-empty list of conditions")
        else:
            conj, parts = None, [cond]
        group = {}
        for i, c in enumerate(parts):
            if isinstance(c, dict) and ("any" in c or "all" in c):
                fail(where, "nested any/all groups are not supported")
            e = self.condition(c, where)
            if i > 0:
                # Qualtrics' own (misspelled) key for joining conditions. Do not "fix" it.
                e["Conjuction"] = conj
            group[str(i)] = e
        group["Type"] = "If"
        return {"0": group, "Type": "BooleanExpression"}

    def flow_order(self):
        """Tag -> position in which questions are first shown (depth-first over the flow)."""
        order, els_of = {}, {key: els for key, _, _, els in self.blocks}
        qtag = {v: k for k, v in self.tx.qids.items()}
        def walk(nodes):
            for n in nodes:
                if "block" in n:
                    for e in els_of.get(n["block"], []):
                        if e != PAGE_BREAK:
                            order.setdefault(qtag[e], len(order))
                for k in ("then", "randomize", "group"):
                    if isinstance(n.get(k), list):
                        walk(n[k])
        walk(self.spec.get("flow") or [])
        return order

    def build_display_logic(self):
        order = self.flow_order()
        for p, cond, where, page in self.pending_logic:
            me = p["DataExportTag"]
            if isinstance(cond, dict):
                for c in cond.get("any") or cond.get("all") or [cond]:
                    tag = c.get("question") if isinstance(c, dict) else None
                    if tag in order and me in order and order[tag] > order[me]:
                        fail(where, "%r is shown after %r in the flow; display logic can only depend on "
                                    "questions shown earlier" % (tag, me))
            self.display_logic(p, cond, where, page)

    def display_logic(self, p, cond, where, page):
        """Show the question only if cond holds. Same condition objects as branches."""
        if self.kind[p["DataExportTag"]] == "timer":
            fail(where, "a timer cannot have display logic")
        tags = []
        if not isinstance(cond, dict):
            fail(where, "show_if needs a condition object")
        parts = cond.get("any") or cond.get("all") or [cond]
        for c in parts:
            if isinstance(c, dict) and "question" in c:
                tags.append(c["question"])
        for tag in tags:
            if tag == p["DataExportTag"]:
                fail(where, "a question cannot depend on itself")
            if tag in self.page_of and self.page_of[tag] == page:
                # Logic on the same page ("inPage") behaves differently in Qualtrics and has
                # no verified example yet.
                fail(where, "%r is on the same page; put a page break between the two questions" % tag)
        self.in_display_logic = True
        try:
            logic = self.branch_logic(cond, where)
        finally:
            self.in_display_logic = False
        logic["inPage"] = False
        p["DisplayLogic"] = logic

    def flow_node(self, n, where):
        if not isinstance(n, dict) or len([k for k in n if k in ("block", "set", "set_variant", "if", "randomize", "group", "end")]) != 1:
            fail(where, "a flow element needs exactly one of block, set, set_variant, if, randomize, group, end")
        if "block" in n:
            if n["block"] not in self.block_ids:
                fail(where, "unknown block %r" % n["block"])
            self.used_blocks.add(n["block"])
            return {"Type": "Standard", "ID": self.block_ids[n["block"]], "FlowID": self.next_fid(), "Autofill": []}
        if "set" in n:
            s = n["set"]
            if not isinstance(s, dict) or not s:
                fail(where, "'set' needs an object of field: value")
            for k in s:
                if k not in self.tx.fields:
                    fail(where, "field %r is not declared in embedded_data" % k)
            return self.embedded([(k, None if v is None else self.tx._pipes(str(v), where)) for k, v in s.items()])
        if "set_variant" in n:
            name = n["set_variant"]
            if not self.tx.variants or name not in self.tx.variants:
                fail(where, "unknown variant %r" % name)
            self.variant_sets.add(name)
            vals = self.tx.token_values(self.tx.variants.index(name))
            return self.embedded(sorted(vals.items()))
        if "if" in n:
            extra = set(n) - {"if", "then", "description"}
            if extra:
                fail(where, "unknown key(s) %s" % sorted(extra))
            node = {"Type": "Branch", "FlowID": self.next_fid(),
                    "Description": n.get("description") or "Branch",
                    "BranchLogic": self.branch_logic(n["if"], where)}
            node["Flow"] = self.flow_list(n.get("then"), where + ".then", allow_empty=False)
            return node
        if "randomize" in n:
            kids = n["randomize"]
            if not isinstance(kids, list) or len(kids) < 2:
                fail(where, "'randomize' needs a list of at least two flow elements")
            sub = n.get("subset", 1)
            if not isinstance(sub, int) or not 1 <= sub <= len(kids):
                fail(where, "subset must be between 1 and %d" % len(kids))
            node = {"Type": "BlockRandomizer", "FlowID": self.next_fid(), "SubSet": sub,
                    "EvenPresentation": bool(n.get("even", True))}
            node["Flow"] = self.flow_list(kids, where + ".randomize", allow_empty=False)
            return node
        if "group" in n:
            node = {"Type": "Group", "FlowID": self.next_fid(), "Description": n.get("description") or "Group"}
            node["Flow"] = self.flow_list(n["group"], where + ".group", allow_empty=False)
            return node
        e = n["end"]
        node = {"Type": "EndSurvey", "FlowID": self.next_fid()}
        if e == "default":
            return node
        if isinstance(e, dict) and set(e) == {"redirect"} and isinstance(e["redirect"], str):
            node.update({"EndingType": "Advanced",
                         "Options": {"Advanced": "true", "SurveyTermination": "Redirect",
                                     "EOSRedirectURL": self.tx._pipes(e["redirect"], where)}})
            return node
        fail(where, "'end' is \"default\" or {\"redirect\": url}")

    def flow_list(self, lst, where, allow_empty=True):
        if not isinstance(lst, list) or (not lst and not allow_empty):
            fail(where, "needs a non-empty list of flow elements")
        return [self.flow_node(n, "%s[%d]" % (where, i)) for i, n in enumerate(lst)]

    def build_flow(self):
        self.used_blocks = set()
        flow = self.flow_list(self.spec.get("flow"), "flow", allow_empty=False)
        # Variant defaults (default-variant words) go into the first embedded-data
        # element, so every token has a value before any text is shown.
        if self.tx.tokens:
            defaults = sorted(self.tx.token_values(0).items())
            if flow and flow[0]["Type"] == "EmbeddedData":
                flow[0]["EmbeddedData"] += self.embedded(defaults)["EmbeddedData"]
                self.fid -= 1   # the temporary element's FlowID was not used
            else:
                flow.insert(0, self.embedded(defaults))
            for name in self.tx.variants[1:]:
                if name not in self.variant_sets:
                    self.notes.append("Variant %r is never set in the flow (no set_variant), so its text is never shown." % name)
        elif self.variant_sets:
            self.notes.append("set_variant is used but no text differs between variants.")
        unused = [b for b, _, _, _ in self.blocks if b not in self.used_blocks]
        if unused:
            fail("flow", "block(s) %s are never placed in the flow" % unused)
        return {"Type": "Root", "FlowID": "FL_1", "Flow": flow, "Properties": {"Count": self.fid + 1}}
