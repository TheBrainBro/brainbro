import re

import pytest

from apps.public.code_highlight import MAX_CODE, highlight_code
from apps.public.note_html import sanitize


def test_a_known_language_is_colored_and_escaped():
    html = highlight_code('const a = "<b>" // c\n', "js")

    assert html == (
        '<span class="code-keyword">const</span> a = '
        '<span class="code-string">&quot;&lt;b&gt;&quot;</span> '
        '<span class="code-comment">// c</span>\n'
    )


@pytest.mark.parametrize("language", ["", "  ", "nope", "no such language"])
def test_an_unknown_or_missing_language_stays_plain(language):
    assert highlight_code("if x: pass\n", language) == ""


def test_long_code_stays_plain():
    assert highlight_code("x = 1\n" * (MAX_CODE // 6 + 1), "python") == ""


def test_the_code_keeps_every_character():
    code = "\n\n\tif True:\n    pass  \n\n"
    html = highlight_code(code, "python")

    assert html
    assert re.sub(r"</?span[^>]*>", "", html) == code


def test_the_colors_survive_the_cleaning():
    html = (
        f"<pre><code>{highlight_code('def f(): return None\n', 'python')}</code></pre>"
    )

    assert sanitize(html) == html
    assert '<span class="code-function">f</span>' in html
