"""Offline inspect/open regressions using the real page merging thresholds."""
from app.context.slicing import count_tokens
from tests.context.test_context import SITE, inspect, open_


def test_substantive_answer_beats_heading_that_repeats_query(web):
    web[SITE] = ("<h2>Harbor permit duration</h2><p>Read the directory.</p>"
                 "<h2>Conditions</h2><p>Harbor permit duration is 12 months from issue.</p>"
                 "<h2>Archives</h2><p>" + "Historical entries. " * 100 + "</p>")
    first = inspect(query="Harbor permit duration")["outline"][0]
    assert "12 months from issue." in open_(first["slice_id"])["content"]


def test_targeted_inspect_skips_unrelated_sections_on_short_page(web):
    web[SITE] = ("<h2>Archive</h2><p>" + "Maintenance records. " * 25 +
                 "</p><h2>Water</h2><p>The intake pressure must stay below 8.25 kPa.</p>")
    first = inspect(query="intake pressure")["outline"][0]
    assert first["tokens"] < 35
    assert "below 8.25 kPa." in open_(first["slice_id"])["content"]


def test_two_passages_preserve_exact_conditions_and_reopen_independently(web):
    filler = "Routine checks are listed elsewhere. " * 8
    pressure = "Outlet pressure is 4.75 kPa. This applies only at sea level."
    rate = "The flow rate cannot exceed 1,250 L/min. Exceptions require written approval."
    web[SITE] = f"<p>{filler}{pressure} {filler}{rate} {filler}</p>"
    a, b = [inspect(query=q)["outline"][0] for q in ("outlet pressure", "flow rate")]
    assert a["slice_id"] != b["slice_id"]
    for item, evidence in ((b, rate), (a, pressure)):
        content = open_(item["slice_id"])["content"]
        assert evidence in content
        assert count_tokens(content) == item["tokens"] < 65
    assert len(web["seen"]) == 1


def test_medium_table_preserves_column_units_and_exact_value(web):
    rows = "".join(f"<tr><td>Station {n}</td><td>{n}.25</td></tr>" for n in range(18))
    web[SITE] = f"<table><tr><th>Station</th><th>Load (kg)</th></tr>{rows}</table>"
    first = inspect(query="Station 14 load")["outline"][0]
    content = open_(first["slice_id"])["content"]
    assert "| Station | Load (kg) |" in content
    assert "| Station 14 | 14.25 |" in content
    assert "Station 0 " not in content and first["tokens"] < 60


def test_wide_matching_row_is_never_replaced_with_unrelated_rows(web):
    note = "Recorded under controlled conditions. " * 21
    web[SITE] = ("<table><tr><th>Location</th><th>Reading (mV)</th><th>Notes</th></tr>"
                 "<tr><td>North</td><td>10</td><td>Preliminary</td></tr>"
                 f"<tr><td>South</td><td>−7.02</td><td>{note}Verified.</td></tr></table>")
    first = inspect(query="South reading")["outline"][0]
    content = open_(first["slice_id"])["content"]
    assert "Reading (mV)" in content
    assert f"| South | −7.02 | {note}Verified. |" in content


def test_buried_quotation_keeps_heading_conditions_and_id_after_refetch(web, monkeypatch):
    from app.context import focus, service

    filler = "The log records ordinary maintenance. " * 33
    quote = "“For sealed tanks only. Wait for stabilization. The amber cutoff is −3.75 °C. Do not round.”"
    web[SITE] = (f"<h1>Handbook</h1><h2>Archive</h2><p>{filler * 12}</p>"
                 f"<h2>Calibration</h2><p>{filler}{quote} {filler}</p>"
                 f"<h2>Appendix</h2><p>{filler * 12}</p>")
    query = "amber cutoff"
    first = inspect(query=query)["outline"][0]
    assert first["title"].startswith("Handbook > Calibration")
    opened = open_(first["slice_id"])
    assert quote in opened["content"]
    assert count_tokens(opened["content"]) == first["tokens"] <= focus.EXCERPT_TOKENS
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", -1)
    assert inspect(query=query)["outline"][0] == first
    assert open_(first["slice_id"]) == opened


def test_long_unpunctuated_record_is_bounded_around_fact(web):
    from app.context import focus

    filler = "ordinary readings " * 70
    fact = "Delta sensor offset −0.875 mV"
    web[SITE] = f"<h2>Record</h2><p>{filler}{fact} {filler}</p>"
    first = inspect(query="Delta sensor offset")["outline"][0]
    content = open_(first["slice_id"])["content"]
    assert fact in content
    assert count_tokens(content) == first["tokens"] <= focus.EXCERPT_TOKENS


def test_buried_table_row_retains_caption_units_across_parts(web):
    rows = "".join(f"<tr><td>Gauge {n}</td><td>{n}.25</td></tr>" for n in range(625))
    web[SITE] = ("<table><caption>Readings in millivolts</caption>"
                 f"<tr><th>Gauge</th><th>Peak</th></tr>{rows}</table>")
    first = inspect(query="Gauge 592 peak")["outline"][0]
    content = open_(first["slice_id"])["content"]
    assert "Readings in millivolts" in content
    assert "| Gauge | Peak |" in content and "| Gauge 592 | 592.25 |" in content


def test_exception_two_sentences_after_price_is_still_in_the_excerpt(web):
    filler = "Maintenance logs are archived each week. " * 8
    claim = "The Juniper permit costs 50 credits. Payment is due on arrival. Residents are exempt."
    web[SITE] = f"<p>{filler}{claim} {filler}</p>"
    first = inspect(query="Juniper permit costs and local exceptions")["outline"][0]
    assert claim in open_(first["slice_id"])["content"]
    assert first["tokens"] <= 180


def test_share_keeps_denominator_even_when_query_does_not_say_total(web):
    for count in (14, 65):
        url = SITE + str(count)
        rows = "".join(f"<tr><td>Area {i}</td><td>{i}.5</td></tr>" for i in range(count))
        total = count * count / 2 + 60
        web[url] = ("<table><tr><th>Location</th><th>Volume (L)</th></tr>" + rows +
                    "<tr><td>Juniper</td><td>42</td></tr><tr><td>Oak</td><td>18</td></tr>"
                    f"<tr><td>Grand total</td><td>{total}</td></tr></table>")
        first = inspect(url, "Juniper share of overall volume")["outline"][0]
        content = open_(first["slice_id"], url)["content"]
        assert "Volume (L)" in content and "| Juniper | 42 |" in content
        assert f"| Grand total | {total} |" in content and first["tokens"] <= 180
