# --
# OTOBO is a web-based ticketing system for service organisations.
# --
# Copyright (C) 2019-2026 Rother OSS GmbH, https://otobo.io/
# --
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more details.
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
# --

"""
Measures how well the configured language model recognizes contact data.

Sends invented mails to the running service and compares the answers field by field.
Run it inside the container of the AI service:

    docker compose exec rag python src/rags/extract_customer_user/evaluate.py

Only the invented mails from tests/ are sent, nothing is stored.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

CASES = ("cases_tuning.json", "cases_check.json")


def ask(url: str, key: str, case: dict, timeout: int) -> dict:
    mail = f"From: {case['from']}\nSubject: {case['subject']}\n\n{case['body']}"
    request = urllib.request.Request(
        url,
        data=json.dumps({"input": {"question": mail}, "config": {}, "kwargs": {}}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"apikey {key}"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(json.load(response)["output"]["generation"])


def same(field: str, actual: str, expected) -> bool:
    if isinstance(expected, list):
        return any(same(field, actual, one) for one in expected)
    if field in ("UserPhone", "UserMobile", "UserFax"):
        return re.sub(r"\D", "", actual) == re.sub(r"\D", "", expected)
    if field.endswith("URL"):
        actual, expected = (re.sub(r"^https?://", "", url).rstrip("/") for url in (actual, expected))
    return " ".join(actual.split()).casefold() == " ".join(expected.split()).casefold()


def compare(result: dict, expected: dict) -> tuple[int, int, int, list[str]]:
    """Returns the number of correct, missed and wrong fields and a description of the errors."""

    correct = missed = wrong = 0
    errors = []
    for part in ("CustomerUser", "CustomerCompany"):
        actual = {field: value for field, value in result[part].items() if field != "UserLogin"}
        for field in sorted(set(actual) | set(expected[part])):
            if field not in actual:
                missed += 1
                errors.append(f"missing: {field}, expected {expected[part][field]!r}")
            elif field not in expected[part]:
                wrong += 1
                errors.append(f"wrong:   {field} = {actual[field]!r}, should be empty")
            elif not same(field, actual[field], expected[part][field]):
                wrong += 1
                errors.append(f"wrong:   {field} = {actual[field]!r}, expected {expected[part][field]!r}")
            else:
                correct += 1
    return correct, missed, wrong, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=f"http://127.0.0.1:{os.getenv('OTOBO_AI_PORT', '8080')}")
    parser.add_argument("--flow", default="extract_customer_user", help="name of the folder below rags/")
    parser.add_argument("--set", choices=CASES, action="append", help="default: all sets")
    parser.add_argument("--case", action="append", help="only the case with this id")
    parser.add_argument("--repeat", type=int, default=1, help="how often each mail is sent, as answers may differ")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per mail")
    options = parser.parse_args()

    key = os.getenv("OTOBO_AI_API_KEY")
    if not key:
        parser.error("OTOBO_AI_API_KEY is not set")

    failed = False
    for name in options.set or CASES:
        cases = json.loads((Path(__file__).parent / "tests" / name).read_text(encoding="utf-8"))
        cases = [case for case in cases if not options.case or case["id"] in options.case]
        cases = cases * options.repeat
        if not cases:
            continue
        totals = [0, 0, 0]
        perfect = 0
        seconds = []
        print(f"\n== {name}: {len(cases)} emails")
        for case in cases:
            start = time.monotonic()
            try:
                result = ask(f"{options.url}/otobo-ai/{options.flow}/invoke", key, case, options.timeout)
            except Exception as error:
                failed = True
                print(f"{'ERROR':<12}{case['id']}: {type(error).__name__}: {error}")
                continue
            seconds.append(time.monotonic() - start)
            if "Error" in result:
                failed = True
                print(f"{'ERROR':<12}{case['id']}: no usable answer of the model ({result['Error']})")
                continue
            *counts, errors = compare(result, case["expected"])
            totals = [total + count for total, count in zip(totals, counts)]
            perfect += not errors
            print(f"{'ok' if not errors else 'DIFFERENT':<12}{case['id']} ({case['about']}), {seconds[-1]:.1f} s")
            for error in errors:
                print(f"            {error}")
            for hint in result["Hints"]:
                print(f"            hint:    {hint['Code']} {hint['Field']}")
        if seconds:
            print(
                f"-- {perfect} of {len(cases)} emails without errors, fields: {totals[0]} correct, "
                f"{totals[1]} missing, {totals[2]} wrong, {sum(seconds) / len(seconds):.1f} s per email on average"
            )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
