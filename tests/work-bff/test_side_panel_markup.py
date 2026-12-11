"""The kit's split view, side panel and composer as the kit's macros write them.

The front end writes this markup in React (`src/work-web/src/frame/side-panel.tsx`,
`features/chat/Composer.tsx`), so the kit's styles and its side-panel.js find their hooks there.
`tests/fixtures/side-panel.de.html` is the macros' markup for the conversation beside an analysis;
this test renders it from the pinned kit, `tests/work-web/frame/side-panel.test.tsx` compares
the front end's markup with it.
"""

from __future__ import annotations

from pathlib import Path

from papaia_kit.ui.macros import extend_environment
from papaia_kit.ui.shell import shell_environment

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "side-panel.de.html"

_TEMPLATE = """\
{%- import "pk/components.html" as pk with context -%}
{%- set tools %}<span class="tools-menu"></span>{% endset -%}
{%- set foot -%}
{{ pk.composer("/c/1", "Nachricht an papaia …", "composer-input",
               placeholder="Nachricht an papaia …", tools=tools,
               note="papaia · arbeitet mit Ihnen im Gespräch") }}
{%- endset -%}
{%- call pk.split(area="analysis") -%}
{%- call pk.split_main() %}<section class="canvas"></section>{% endcall %}
{{ pk.side_panel("analysis-conv", "Gespräch mit papaia", symbol="messages-square", foot=foot) }}
{%- endcall %}
"""


def _markup() -> str:
    env = shell_environment()
    extend_environment(env)
    return env.from_string(_TEMPLATE).render(pk_lang="de", pk_csrf="token")


def test_the_fixture_is_the_kits_markup() -> None:
    assert _markup() + "\n" == FIXTURE.read_text(encoding="utf-8")
