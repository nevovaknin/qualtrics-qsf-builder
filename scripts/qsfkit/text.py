"""Turning spec text into Qualtrics HTML: escaping, right-to-left wrapper, variant tokens, piping."""
import html
import re

from .common import NAME_RE, PIPE_RE, fail

class TextRenderer:
    """Turns spec text into Qualtrics HTML, with variant tokens and piping."""

    def __init__(self, spec):
        v = spec.get("variants")
        self.variants = None
        self.tokens = {}       # tuple of words (one per variant) -> field name
        if v:
            names = v.get("names")
            if not isinstance(names, list) or len(names) < 2 or len(set(names)) != len(names):
                fail("variants", "'names' must list at least two different variant names")
            if v.get("default", names[0]) not in names:
                fail("variants", "'default' must be one of %s" % names)
            prefix = v.get("field_prefix", "v_")
            if not NAME_RE.match(prefix.rstrip("_") or "x"):
                fail("variants", "field_prefix must be letters, digits and underscores")
            default = v.get("default", names[0])
            # Default variant first: its words are the embedded-data default values.
            self.variants = [default] + [n for n in names if n != default]
            self.prefix = prefix
        self.direction = "rtl"
        self.loop_fields = 0   # number of loop fields in the block being built (0: not a loop)
        self.rtl_wrapper = True
        self.qids = {}         # tag -> QID
        self.kinds = {}        # tag -> spec type
        self.fields = set()

    # -- variants -------------------------------------------------------------
    def _variant_texts(self, value, where):
        """Return a list of plain strings, one per variant (default first)."""
        if isinstance(value, dict):
            if not self.variants:
                fail(where, "text has variants %s but the spec has no 'variants' section" % sorted(value))
            missing = [n for n in self.variants if n not in value]
            extra = [n for n in value if n not in self.variants]
            if missing or extra:
                fail(where, "variant keys must be exactly %s (missing %s, unknown %s)" % (self.variants, missing, extra))
            return [self._join(value[n], where) for n in self.variants]
        return [self._join(value, where)]

    @staticmethod
    def _join(value, where):
        if value is None:
            return ""
        if isinstance(value, list):
            if not all(isinstance(x, str) for x in value):
                fail(where, "a list of paragraphs must contain only strings")
            return "\n\n".join(value)
        if not isinstance(value, str):
            fail(where, "text must be a string, a list of paragraphs, or a variants object")
        return value

    def _segments(self, value, where):
        """Split text into ("lit", text) and ("tok", field) segments."""
        texts = self._variant_texts(value, where)
        if len(texts) == 1 or all(t == texts[0] for t in texts):
            return [("lit", texts[0])]
        # Word-by-word diff. Separators (spaces, newlines) come from the default variant.
        split = [re.split(r"(\s+)", t) for t in texts]
        counts = [len(s[0::2]) for s in split]
        if len(set(counts)) != 1:
            detail = ", ".join("%s: %d words" % (n, c) for n, c in zip(self.variants, counts))
            fail(where, "the variants differ in word count (%s). The word-by-word method needs the same "
                        "number of words in every variant. Rewrite so that only single words differ, or "
                        "make one question per variant and choose between them with a branch." % detail)
        segs = []
        base = split[0]
        for i, word in enumerate(base):
            if i % 2:                       # separator
                segs.append(("lit", word))
                continue
            words = tuple(s[i] for s in split)
            if all(w == words[0] for w in words):
                segs.append(("lit", word))
            else:
                field = self.tokens.get(words)
                if field is None:
                    field = "%s%03d" % (self.prefix, len(self.tokens) + 1)
                    self.tokens[words] = field
                segs.append(("tok", field))
        return segs

    # -- piping ---------------------------------------------------------------
    def _pipes(self, s, where):
        def rep(m):
            kind, name = m.group(1), m.group(2)
            if kind == "loop":
                # Loop & Merge field N of the current row: only inside a loop block.
                if not self.loop_fields:
                    fail(where, "{{loop:%s}} is only allowed in a block with a 'loop'" % name)
                if not name.isdigit() or not 1 <= int(name) <= self.loop_fields:
                    fail(where, "{{loop:%s}}: the loop has fields 1 to %d" % (name, self.loop_fields))
                return "${lm://Field/%s}" % name
            if kind == "field":
                if name not in self.fields:
                    fail(where, "{{field:%s}} is not declared in embedded_data" % name)
                return "${e://Field/%s}" % name
            if name not in self.qids:
                fail(where, "{{%s:%s}} refers to an unknown question tag" % (kind, name))
            if kind == "answer":
                if self.kinds[name] not in ("short_text", "essay", "long_text"):
                    fail(where, "{{answer:%s}} needs a text-entry question; use {{choice:%s}} for choices" % (name, name))
                return "${q://%s/ChoiceTextEntryValue}" % self.qids[name]
            if self.kinds[name] not in ("single", "multi"):
                fail(where, "{{choice:%s}} needs a single or multi question" % name)
            return "${q://%s/ChoiceGroup/SelectedChoices}" % self.qids[name]
        return PIPE_RE.sub(rep, s)

    def render(self, value, where, fmt="text", wrap=False):
        """Return Qualtrics HTML for a spec text value."""
        out = []
        for kind, s in self._segments(value, where):
            if kind == "tok":
                out.append("${e://Field/%s}" % s)
            elif fmt == "html":
                out.append(s)
            else:
                out.append(html.escape(s, quote=False).replace("\n", "<br>"))
        res = self._pipes("".join(out), where)
        if wrap and self.direction == "rtl" and self.rtl_wrapper:
            res = '<div dir="rtl" style="text-align:right">%s</div>' % res
        return res

    def token_values(self, variant_index):
        return {f: self._pipes(words[variant_index], "variant token %s" % f) for words, f in self.tokens.items()}
