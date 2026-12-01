"""Constants, patterns and errors shared by the builder modules."""
import re

# spec type -> (QuestionType, Selector, SubSelector) found in Qualtrics exports
TYPES = {
    "text": ("DB", "TB", None),                 # descriptive text, no answer
    "short_text": ("TE", "SL", None),           # one-line text entry
    "essay": ("TE", "ESTB", None),              # essay text box
    "long_text": ("TE", "ML", None),            # multi-line text entry
    "single": ("MC", "SAVR", "TX"),             # single answer, vertical
    "multi": ("MC", "MAVR", "TX"),              # multiple answers, vertical
    "sliders": ("Slider", "HSLIDER", None),     # one or more horizontal sliders on one question
    "matrix": ("Matrix", "Likert", "SingleAnswer"),
    "timer": ("Timing", "PageTimer", None),     # page timer, invisible to participants
    "browser_info": ("Meta", "Browser", None),  # records browser, system and screen size; invisible
    "form": ("TE", "FORM", None),               # several labelled text fields in one question
}
# "layout" option for choice questions -> (Selector, SubSelector). A dropdown list has
# no SubSelector in real exports.
LAYOUTS = {("single", "vertical"): ("SAVR", "TX"), ("single", "horizontal"): ("SAHR", "TX"),
           ("single", "dropdown"): ("DL", None), ("single", "columns"): ("SACOL", "TX"),
           ("multi", "vertical"): ("MAVR", "TX"), ("multi", "horizontal"): ("MAHR", "TX"),
           ("multi", "columns"): ("MACOL", "TX")}
ANSWERABLE = {"short_text", "essay", "long_text", "single", "multi", "sliders", "matrix", "form"}
# Random order of choices (matrix: of rows), as found in real exports for these types.
RANDOMIZABLE = {"single", "multi", "matrix"}
# Exactly how Qualtrics exports "randomize the order of all choices".
RANDOMIZE_ALL = {"Advanced": None, "TotalRandSubset": "", "Type": "All"}

# Keys removed from every template payload: logic, code and per-study extras that
# would point at questions that do not exist in the new survey.
STRIP_KEYS = ("DisplayLogic", "SkipLogic", "InPageDisplayLogic", "QuestionJS", "Randomization",
              "DynamicChoices", "DynamicChoicesData", "VariableNaming", "AnalyzeChoices",
              "RecodeValues", "ScoringCategories")

# Element kinds copied from the template besides BL/FL/SO/QC/SQ. Others (notes,
# triggers, actions) refer to the template survey's own content and are dropped.
KEEP_KINDS = ("RS", "PROJ", "SCO", "STAT", "PL")

RTL_LANGUAGES = {"AR", "HE", "FA", "UR", "PS", "YI"}

OPTIONS = {  # spec survey.options key -> (SO key, converter)
    "title": ("SurveyTitle", str),
    "back_button": ("BackButton", lambda v: "true" if v else "false"),
    "save_and_continue": ("SaveAndContinue", lambda v: "true" if v else "false"),
    "progress_bar": ("ProgressBarDisplay", str),
    "anonymize": ("AnonymizeResponse", lambda v: "Yes" if v else "No"),
    "next_button": ("NextButton", str),
    "previous_button": ("PreviousButton", str),
    "partial_data": ("PartialData", str),
}

PLACEHOLDER_RE = re.compile(r"\[\[(.+?)\]\]")
PIPE_RE = re.compile(r"\{\{\s*(answer|choice|field|loop)\s*:\s*([^}\s]+)\s*\}\}")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")          # embedded-data fields, variant prefixes
# Data export tags: Qualtrics accepts almost anything (real exports have "Q1 RP1"). Refuse
# only what breaks JSON-safe piping syntax. Tags with spaces cannot be piped with {{answer:..}}.
TAG_RE = re.compile(r"^[^\s{}\"\\]([^{}\"\\]*[^\s{}\"\\])?$")
PAGE_BREAK = "PB"


class SpecError(Exception):
    """The spec or template cannot be built. The message says what to fix."""


def fail(where, msg):
    raise SpecError("%s: %s" % (where, msg) if where else msg)
