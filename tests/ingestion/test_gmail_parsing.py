"""The HTML-to-text reader shared by incoming Business mail and saved documents."""

import pytest
from argus.domain.ingestion.gmail.html_text import html_to_text


@pytest.mark.parametrize(
    "markup",
    [
        "<div hidden>secret</div>shown",
        '<span aria-hidden="true">secret</span>shown',
        '<p style="VISIBILITY : hidden">secret</p>shown',
        "<template><p>secret</p></template>shown",
        "<script>var a = '</div>secret';</script>shown",
        "<div style='display:none'><div><br>secret</div></div>shown",
        # A stray end tag of another element cannot end the hidden region.
        "<div hidden></p></span>secret</div>shown",
        "<div hidden><div></div>secret</div>shown",
        "<section hidden><div>secret</section>shown",
    ],
)
def test_hidden_markup_is_dropped(markup):
    assert html_to_text(markup) == "shown"


def test_an_unclosed_hidden_element_hides_everything_after_it():
    assert html_to_text("<p>visible</p><div hidden>secret<p>more secret") == "visible"
