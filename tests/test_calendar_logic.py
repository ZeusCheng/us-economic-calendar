import importlib.util
import sys
from datetime import datetime
from pathlib import Path

MODULE_PATH = Path(__file__).parents[1] / "scripts" / "generate_calendar.py"
spec = importlib.util.spec_from_file_location("calendar_module", MODULE_PATH)
calendar = importlib.util.module_from_spec(spec)

# dataclasses resolves the module through sys.modules during import.
sys.modules[spec.name] = calendar
assert spec.loader is not None
spec.loader.exec_module(calendar)


def test_cpi_variants_are_distinct():
    assert calendar.event_variant("CPI", "Core CPI m/m") == "core"
    assert calendar.event_variant("CPI", "CPI m/m") == "mm"
    assert calendar.event_variant("CPI", "CPI y/y") == "yy"


def test_retail_variants_are_distinct():
    assert calendar.event_variant("RETAIL", "Core Retail Sales m/m") == "core"
    assert calendar.event_variant("RETAIL", "Retail Sales m/m") == "headline"


def test_housing_variants_are_distinct():
    assert calendar.event_variant("HOUSING_STARTS", "Building Permits") == "permits"
    assert calendar.event_variant("HOUSING_STARTS", "Housing Starts") == "starts"


def test_market_titles():
    assert "Core CPI" in calendar.canonical_market_title("CPI", "Core CPI m/m", "")
    assert "Core Retail" in calendar.canonical_market_title(
        "RETAIL", "Core Retail Sales m/m", ""
    )
    assert "Building Permits" in calendar.canonical_market_title(
        "HOUSING_STARTS", "Building Permits", ""
    )


def test_xml_time_is_converted_from_utc_to_new_york():
    result = calendar.parse_ff_datetime("07-14-2026", "12:30pm")
    assert result is not None
    assert result.hour == 8
    assert result.minute == 30


def test_2027_june_fomc_is_june_9(monkeypatch):
    monkeypatch.setattr(calendar, "YEARS", (2026, 2027))
    events = calendar.get_fomc_events()
    june = [
        e for e in events
        if e.key == "FOMC" and e.start.year == 2027 and e.start.month == 6
    ]
    assert len(june) == 1
    assert june[0].start.day == 9


def test_official_january_schedule_and_rendered_alerts(tmp_path, monkeypatch):
    """Run the real generator end to end using official January schedule rows."""
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 26, 14, 0, tzinfo=calendar.UTC)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)

    fixtures = Path(__file__).parent / "fixtures"
    link_bls = "https://www.bls.gov/schedule/2027/01_sched_list.htm"
    link_bea = "https://www.bea.gov/news/schedule/next-year"
    pages = {
        link_bls: (fixtures / "bls-2027-01.html").read_text(),
        link_bea: (fixtures / "bea-2027-01.html").read_text(),
    }
    monkeypatch.setattr(calendar, "datetime", FrozenDateTime)
    monkeypatch.setattr(calendar, "YEARS", (2026, 2027))
    monkeypatch.setattr(calendar, "fetch", lambda url, **_: pages.get(url, ""))
    monkeypatch.setattr(calendar, "get_fair_economy_ics_events", lambda: ([], 1))
    monkeypatch.setattr(calendar, "get_forex_factory_events", lambda: ([], 1))
    monkeypatch.setattr(calendar, "get_fred_events", lambda: ([], {}))
    monkeypatch.setattr(calendar, "OUT_DIR", tmp_path)
    monkeypatch.setattr(calendar, "OUT_ICS", tmp_path / "us-economic-calendar.ics")
    monkeypatch.setattr(calendar, "OUT_HTML", tmp_path / "index.html")
    # Do not depend on preserved entries in the published feed.
    calendar.main()

    content = calendar.OUT_ICS.read_bytes()
    blocks = [
        part.split("END:VEVENT", 1)[0].splitlines()
        for part in "\n".join(calendar.unfold_ics(content.decode())).split("BEGIN:VEVENT")[1:]
    ]
    events = {}
    for lines in blocks:
        key = next(line.split(":", 1)[1] for line in lines if line.startswith("X-ROY-KEY:"))
        start = next(line.split(":", 1)[1] for line in lines if line.startswith("DTSTART;"))
        events.setdefault((key, start), []).append(lines)
    for key, et, taipei, alarms in (
        ("JOLTS", "20270105T100000", "2027-01-05 23:00", {"TRIGGER:-PT30M"}),
        ("NFP", "20270108T083000", "2027-01-08 21:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("CPI", "20270113T083000", "2027-01-13 21:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("PPI", "20270114T083000", "2027-01-14 21:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("GDP", "20270128T083000", "2027-01-28 21:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("PCE", "20270128T083000", "2027-01-28 21:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("FOMC", "20271117T140000", "2027-11-18 03:00", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
        ("FOMC_PRESS", "20271117T143000", "2027-11-18 03:30", {"TRIGGER:-PT30M", "TRIGGER:-PT60M"}),
    ):
        (lines,) = events[key, et]
        assert {line for line in lines if line.startswith("TRIGGER:")} == alarms
        assert datetime.strptime(et, "%Y%m%dT%H%M%S").replace(tzinfo=calendar.ET).astimezone(
            calendar.TPE).strftime("%Y-%m-%d %H:%M") == taipei
    assert not any(key in {"FOMC", "FOMC_PRESS"} and start[:8] in {"20271027", "20271208"}
                   for key, start in events)


def test_monthly_bls_wrong_year_and_undated_rows_are_ignored():
    fixture = Path(__file__).parent / "fixtures" / "bls-2027-01.html"
    html = fixture.read_text()
    assert calendar.parse_bls_schedule(html, "https://example.com", 2026, 1) == []
    assert calendar.parse_bls_schedule(html.replace("08:30 AM", "TBD"),
                                       "https://example.com", 2027, 1)[0].key == "JOLTS"
    assert len(calendar.parse_bls_schedule(html.replace("08:30 AM", "TBD"),
                                          "https://example.com", 2027, 1)) == 1


def test_bea_without_release_year_does_not_use_reference_year():
    fixture = Path(__file__).parent / "fixtures" / "bea-2027-01.html"
    assert calendar.parse_bea_schedule(fixture.read_text().replace("Year 2027", "Date"),
                                       "https://example.com") == []
