#!/usr/bin/env python3
"""Merge the local sport calendar with the public alpine skiing schedule."""
import os
import pathlib
import re
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = ROOT / "sport-mix-v3.ics"
OUT = ROOT / "sport-mix-ski.ics"

def parse_components(raw, *, allow_missing_footer=False):
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"\n[ \t]", "", raw)
    lines = [line for line in raw.lstrip("\ufeff").split("\n") if line]
    if not lines or lines[0].upper() != "BEGIN:VCALENDAR":
        raise ValueError("Input is not an iCalendar document")
    if allow_missing_footer and lines[-1].upper() != "END:VCALENDAR":
        lines.append("END:VCALENDAR")
    stack = []
    parts = []
    start = 0
    for i, line in enumerate(lines):
        if line.upper().startswith("BEGIN:"):
            if len(stack) == 1:
                start = i
            stack.append(line[6:].upper())
        elif line.upper().startswith("END:"):
            if not stack or stack[-1] != line[4:].upper():
                raise ValueError("Malformed iCalendar component")
            name = stack.pop()
            if len(stack) == 1 and name in ("VEVENT", "VTIMEZONE"):
                parts.append(lines[start:i+1])
    if stack or lines[-1].upper() != "END:VCALENDAR":
        raise ValueError("Incomplete iCalendar document")
    return parts

def prop(line):
    return line.split(":", 1)[0].split(";", 1)[0].upper()

def safe_ski_event(component):
    # Keep only event properties needed for display and recurrence. In
    # particular, never publish subscription URLs, attendee data or alarms.
    allowed = {"UID", "DTSTAMP", "DTSTART", "DTEND", "DURATION",
               "SUMMARY", "LOCATION", "TRANSP", "STATUS", "SEQUENCE",
               "RECURRENCE-ID", "RRULE", "EXDATE", "RDATE", "LAST-MODIFIED",
               "CREATED"}
    rows = ["BEGIN:VEVENT"]
    level = 0
    for line in component[1:-1]:
        p = prop(line)
        if p == "BEGIN":
            level += 1
        elif p == "END":
            level -= 1
        elif level == 0 and p in allowed:
            rows.append(line)
    if not all(any(prop(line) == name for line in rows)
               for name in ("UID", "DTSTART", "SUMMARY")):
        raise ValueError("Ski event is missing a required field")
    return rows + ["END:VEVENT"]

def event_identity(component):
    def value(name):
        return next((line for line in component if prop(line) == name), "")
    return value("UID"), value("RECURRENCE-ID")

def fold(line):
    # RFC 5545 folds by octets, not characters; keep UTF-8 code points intact.
    chunks, part, length = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if length + width > 75:
            chunks.append(part)
            part, length = " ", 1
        part += char
        length += width
    chunks.append(part)
    return "\r\n".join(chunks)

def merge(base, ski):
    base_parts = parse_components(base, allow_missing_footer=True)
    ski_parts = parse_components(ski)
    ski_events = [safe_ski_event(c) for c in ski_parts if c[0].upper() == "BEGIN:VEVENT"]
    base_events = [c for c in base_parts if c[0].upper() == "BEGIN:VEVENT"]
    if not base_events or not ski_events:
        raise ValueError("Both calendars must contain events")
    zones = {}
    for c in base_parts + ski_parts:
        if c[0].upper() == "BEGIN:VTIMEZONE":
            key = next((l for l in c if prop(l) == "TZID"), None)
            if key:
                zones.setdefault(key, c)
    events = {}
    for c in base_events + ski_events:
        ident = event_identity(c)
        if not ident[0]:
            raise ValueError("Event has no UID")
        events.setdefault(ident, c)
    rows = ["BEGIN:VCALENDAR", "VERSION:2.0",
            "PRODID:-//Smartmirror//Sport Mix und Ski Alpin//DE",
            "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
            "X-WR-CALNAME:Sport Mix und Ski Alpin",
            "X-WR-TIMEZONE:Europe/Zurich"]
    for c in list(zones.values()) + list(events.values()):
        rows.extend(c)
    rows.append("END:VCALENDAR")
    print(f"Sport: {len(base_events)} events; ski: {len(ski_events)} events; combined: {len(events)} events")
    return "\r\n".join(fold(line) for line in rows) + "\r\n"

def main():
    url = os.environ.get("SKI_ALPIN_ICS_URL", "").strip()
    if not url:
        raise SystemExit("Missing repository secret SKI_ALPIN_ICS_URL")
    if url.lower().startswith("http://"):
        url = "https://" + url[7:]
    if not url.lower().startswith("https://"):
        raise SystemExit("Use the HTTPS version of the ski calendar URL")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SmartMirrorCalendar/1.0",
                                                      "Accept": "text/calendar, */*"})
        with urllib.request.urlopen(req, timeout=40) as response:
            if not response.geturl().lower().startswith("https://"):
                raise ValueError("Insecure HTTP redirect")
            data = response.read(8_000_001)
        if len(data) > 8_000_000:
            raise ValueError("Source calendar is too large")
        ski = data.decode("utf-8-sig")
    except Exception:
        # Don't print exception strings containing the secret URL.
        raise SystemExit("Unable to retrieve the skiing calendar securely") from None
    result = merge(BASE.read_text(encoding="utf-8-sig"), ski)
    OUT.write_bytes(result.encode("utf-8"))

if __name__ == "__main__":
    main()
