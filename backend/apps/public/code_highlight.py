"""
Colors in a published note's code blocks, for the pages a blog serves itself:
the page arrives colored and needs no script. The classes are the app's
(`frontend/src/lib/codeHighlight.ts`), so the colors come from its stylesheet,
in light and dark; the two split code into tokens their own way.
"""

from markdown_it.common.utils import escapeHtml
from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, Operator, String
from pygments.util import ClassNotFound

# Longer code stays plain: coloring it would hold up the page.
MAX_CODE = 100_000

# The most specific first: `Keyword.Constant` (`True`, `null`) is a number's
# color and `Keyword.Type` a type's, as in the app.
CLASSES = (
    (Keyword.Constant, "code-number"),
    (Keyword.Type, "code-type"),
    (Keyword, "code-keyword"),
    (Operator.Word, "code-keyword"),
    (String, "code-string"),
    (Number, "code-number"),
    (Comment, "code-comment"),
    (Name.Function, "code-function"),
    (Name.Class, "code-type"),
    (Name.Tag, "code-type"),
)


def token_class(token_type):
    for kind, name in CLASSES:
        if token_type in kind:
            return name
    return None


def lexer_for(language):
    try:
        # As written: no blank lines dropped or added.
        return get_lexer_by_name(language, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return None


def highlight_code(code, language, _attrs=None):
    """
    `code` as HTML with its colors, escaped, for markdown-it's `highlight`;
    "" leaves it plain: an unknown or missing language, or too long.
    """
    language = language.strip()
    lexer = lexer_for(language) if language and len(code) <= MAX_CODE else None
    if lexer is None:
        return ""
    runs = []
    for token_type, text in lexer.get_tokens(code):
        kind = token_class(token_type)
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(text)
        else:
            runs.append((kind, [text]))
    # Lexers may rewrite what they read (tabs, line endings): then it's plain.
    if "".join(text for _, parts in runs for text in parts) != code:
        return ""
    html = []
    for kind, parts in runs:
        text = escapeHtml("".join(parts))
        html.append(f'<span class="{kind}">{text}</span>' if kind and text else text)
    return "".join(html)
