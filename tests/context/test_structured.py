"""Fictional tables and accessible charts through the real routes."""
from app.context.slicing import count_tokens
from tests.context.test_context import SITE, codes, inspect, open_


def selected(query, kind):
    item = next(r for r in inspect(query=query)["outline"] if r["kind"] == kind)
    opened = open_(item["slice_id"])
    assert opened["kind"] == kind
    assert count_tokens(opened["content"]) == item["tokens"]
    return opened


def test_late_row_group_keeps_both_header_levels_units_and_footnotes(web):
    rows = "".join(f"<tr><th scope=row>North {n}</th><td>0</td><td>{n}</td><td>4</td></tr>"
                   for n in range(450))
    web[SITE] = f"""<table aria-describedby="source"><caption>Reservoirs (m³)</caption>
        <thead><tr><th rowspan=2>Site</th><th colspan=2>2025</th><th>2026</th></tr>
        <tr><th>Low</th><th>High</th><th>Low</th></tr></thead><tbody>{rows}
        <tr><th rowspan=2 scope=rowgroup>Juniper</th><td>−3.25</td><td>1,240*</td><td>0</td></tr>
        <tr><td>1.50</td><td>—</td><td>6.25</td></tr></tbody>
        <tfoot><tr><td colspan=4>* Excludes runoff.</td></tr></tfoot></table>
        <p id="source">Provisional readings only.</p>"""
    content = selected("Juniper high", "table")["content"]
    assert "Reservoirs (m³)" in content
    assert "| Site | 2025 | 2025 | 2026 |" in content and "| Site | Low | High | Low |" in content
    assert "| Juniper | −3.25 | 1,240* | 0 |" in content
    assert "| Juniper | 1.50 | — | 6.25 |" in content
    assert content.count("* Excludes runoff.") == 1 and "Provisional readings only." in content
    assert "North 0 " not in content and count_tokens(content) < 180


def test_row_headers_do_not_turn_first_observation_into_column_names(web):
    rows = "".join(f"<tr><th scope=row>Sample {n}</th><td>{n}.5</td></tr>" for n in range(200))
    web[SITE] = f"<table>{rows}</table>"
    content = selected("Sample 185", "table")["content"]
    assert "| Sample 185 | 185.5 |" in content
    assert "Sample 0 " not in content and "Sample 1 " not in content


def test_accessible_svg_only_reports_explicit_point_values(web):
    web[SITE] = """<svg role="img" aria-labelledby="name description">
        <title id="name">Quarterly output</title><desc id="description">Energy in MWh</desc>
        <rect width="812" height="409" aria-label="Q1: 0 MWh"/>
        <g aria-label="Q2" aria-valuetext="−7.50 MWh"></g>
        <rect width="91" height="324"><title>Q3: unavailable</title></rect>
        <g aria-hidden="true"><text>Hidden 555</text></g></svg>"""
    opened = selected("Quarterly output", "chart")
    text = opened["content"]
    assert "Energy in MWh" in text and "Q1: 0 MWh" in text
    assert "Q2" in text and "−7.50 MWh" in text and "Q3: unavailable" in text
    assert not any(v in text for v in ("812", "409", "324", "555"))
    assert "partial" in codes(opened)


def test_aria_chart_uses_referenced_units_and_zero_without_filling_gaps(web):
    web[SITE] = """<div role="img" aria-label="Daily chart" aria-describedby="units">
        <span aria-label="Monday" aria-valuenow="0"></span>
        <span aria-label="Tuesday"></span></div><p id="units">Volume in litres</p>"""
    text = selected("Daily chart", "chart")["content"]
    assert "Volume in litres" in text and "Monday" in text and "Tuesday" in text
    assert text.count("0") == 1


def test_linked_footnote_and_group_boundary(web):
    web[SITE] = """<table><thead><tr><th>Bay</th><th>Cost (€)</th></tr></thead>
        <tbody><tr><th scope=rowgroup rowspan=0>A</th><td>0</td></tr>
        <tr><td>10<sup><a href="#n">†</a></sup></td></tr></tbody>
        <tbody><tr><th scope=row>B</th><td>22</td></tr></tbody></table>
        <p id="n">† Includes docking.</p>"""
    content = selected("Bay cost", "table")["content"]
    assert "| A | 10† |" in content and "| B | 22 |" in content
    assert "† Includes docking." in content


def test_scale_outside_caption_and_visible_footer_total(web):
    rows = "".join(f"<tr><th scope=row>Line {n}</th><td>{n}</td></tr>" for n in range(300))
    web[SITE] = f"""<p>(In millions of euros)</p><table><caption>Annual spending</caption>
        <thead><tr><th>Account</th><th>Balance</th></tr></thead>
        <tbody>{rows}</tbody><tfoot><tr><th scope=row>Total spending</th><td>44,850</td></tr></tfoot>
        </table>"""
    content = selected("Total spending balance", "table")["content"]
    assert "Annual spending" in content and "(In millions of euros)" in content
    assert "| Account | Balance |" in content and "| Total spending | 44,850 |" in content


def test_long_table_notes_remain_searchable_without_repeating_per_part(web):
    rows = "".join(f"<tr><th scope=row>Line {n}</th><td>{n}</td></tr>" for n in range(400))
    web[SITE] = f"""<table><caption>Annual spending</caption>
        <thead><tr><th>Account</th><th>Balance</th></tr></thead><tbody>{rows}</tbody>
        <tfoot><tr><td colspan=2>{"Reconciled against receipts. " * 20}Excludes escrow transfers.</td></tr></tfoot>
        </table>"""
    note = selected("escrow transfers", "section")
    assert "Excludes escrow transfers." in note["content"]
    assert "receipts" not in selected("Line 371", "table")["content"]
