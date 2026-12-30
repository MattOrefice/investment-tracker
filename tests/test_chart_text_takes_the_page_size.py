"""Chart text at the page's size, in the page's typeface (December 2026).

Streamlit's chart theme sizes a chart's text from the page's own type: 12px at 1,440 and
16.5px at 3,408, where the root font grows. Our figures overrode it with 9 to 15 pixels,
and some with "sans-serif" or "Arial", so on a big monitor a chart's labels were the
smallest text on the page, and in another face. Nothing in pages/*.py or src/charts.py
gives chart text a size or a family now: no font, textfont, annotation_font or title font
with a size or a family, and no tickfont_size, font_size or annotation_font_size. Marker
sizes are not text, and SAA's uniformtext (how small a bar's label may get before it is
hidden) stays.

src/reports.py keeps its own sizes: the PDF draws its charts at a fixed size, and it sets
the 11 on its correlation bars' y-axis itself, which the shared chart no longer does.

The source is read, not rendered: a size set on a branch a render does not take is still
a size.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = sorted((ROOT / "pages").glob("*.py")) + [ROOT / "src" / "charts.py"]


def _is_font(name: "str | None") -> bool:
    """A key that holds chart text's font: font, textfont, tickfont, annotation_font,
    title_font, insidetextfont, ..."""
    return bool(name) and name.endswith("font")


def _is_font_setting(name: "str | None") -> bool:
    """A flattened key that sets one: tickfont_size, font_size, annotation_font_family."""
    return bool(name) and (name.endswith("font_size") or name.endswith("font_family"))


def _pairs(node: ast.AST) -> "list[tuple[str | None, ast.AST]]":
    """A call's keywords, or a dict literal's string keys, with their values."""
    if isinstance(node, ast.Call):
        return [(k.arg, k.value) for k in node.keywords]
    if isinstance(node, ast.Dict):
        return [(k.value if isinstance(k, ast.Constant) and isinstance(k.value, str) else None, v)
                for k, v in zip(node.keys, node.values)]
    return []


def font_settings(source: str) -> "list[tuple[int, str]]":
    """(line, what) for every size or family the source gives chart text."""
    found = []
    for node in ast.walk(ast.parse(source)):
        for name, value in _pairs(node):
            if _is_font_setting(name):
                found.append((value.lineno, name))
            elif _is_font(name):
                found += [(v.lineno, f"{name}.{inner}") for inner, v in _pairs(value)
                          if inner in ("size", "family")]
    return sorted(found)


def test_no_chart_text_on_a_page_has_a_size_or_a_family_of_its_own():
    assert len(SOURCES) >= 17, [p.name for p in SOURCES]
    found = {p.relative_to(ROOT).as_posix(): font_settings(p.read_text(encoding="utf-8"))
             for p in SOURCES}
    assert {path: hits for path, hits in found.items() if hits} == {}


def test_the_pdf_keeps_its_own_sizes():
    """The report's charts are drawn at a fixed size, and keep theirs: among them the 11 on
    the correlation bars' labels, which src/charts.py set until the pages stopped."""
    report = (ROOT / "src" / "reports.py").read_text(encoding="utf-8")
    assert {"font.size", "font.family"} <= {w for _, w in font_settings(report)}
    [bars] = [ast.unparse(n) for n in ast.walk(ast.parse(report))
              if isinstance(n, ast.Call) and ast.unparse(n.func) == "fig_corr.update_layout"]
    assert [w for _, w in font_settings(bars)] == ["font.family", "font.size", "tickfont_size"]
    assert "tickfont_size=11" in bars


def test_every_way_of_giving_chart_text_a_size_or_a_family_is_found():
    """The reader's own control: each spelling the pages used is caught, and what is not
    text is not."""
    caught = font_settings(
        "fig.update_layout(font=dict(family='sans-serif', size=12, color='#333'))\n"
        "go.Bar(textfont=dict(color='white', size=13, family='Arial'))\n"
        "fig.add_hline(y=0, annotation_font_size=10, annotation_font=dict(size=11))\n"
        "fig.update_layout(title=dict(text='t', font=dict(size=15)), legend=dict(font_size=11))\n"
        "fig.update_yaxes(tickfont_size=11)\n"
        "fig.update_layout(**{'title_font': {'size': 14}, 'font_family': 'Arial'})\n")
    assert caught == [
        (1, "font.family"), (1, "font.size"), (2, "textfont.family"), (2, "textfont.size"),
        (3, "annotation_font.size"), (3, "annotation_font_size"), (4, "font.size"),
        (4, "font_size"), (5, "tickfont_size"), (6, "font_family"), (6, "title_font.size")]
    assert font_settings(
        "go.Scatter(marker=dict(size=8), textfont=dict(color='white'))\n"
        "fig.update_layout(uniformtext=dict(minsize=10, mode='hide'), font=dict(color='#333'))\n"
        "st.markdown('<span style=\"font-size:0.8rem\">x</span>')\n") == []
