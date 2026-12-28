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

"""Checks of the verification step. They need no language model: pytest tests/"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import verification as v  # noqa: E402

MAIL = """From: Eva Meier <eva.meier@meier-bau.example>
Subject: Test

Hallo, bitte anrufen.

Eva Meier
*Meier  Bau GmbH*
Gartenweg 3, D-01067 Dresden, Deutschland
Tel. +49 (0)351 / 0000-12
> Maxim Zitat <maxim@zitat.example>
"""


def answer(requester=None, company=None, **other):
    return {"is_forwarded": False, "requester": requester or {}, "company": company or {}, "other_people": [], **other}


def test_complete():
    result = v.build_proposal(answer(
        dict(firstname="Eva", lastname="Meier", email="eva.meier@meier-bau.example", phone="+49 351 0000-12"),
        dict(name="Meier Bau GmbH", street="Gartenweg 3", zip="01067", city="Dresden", country="Deutschland"),
    ), MAIL, [])
    assert result["CustomerUser"] == {
        "UserFirstname": "Eva", "UserLastname": "Meier", "UserEmail": "eva.meier@meier-bau.example",
        "UserLogin": "eva.meier@meier-bau.example", "UserPhone": "+49 351 0000-12",
    }
    assert result["CustomerCompany"] == {
        "CustomerCompanyName": "Meier Bau GmbH", "CustomerCompanyStreet": "Gartenweg 3",
        "CustomerCompanyZIP": "01067", "CustomerCompanyCity": "Dresden", "CustomerCompanyCountry": "Germany",
    }
    assert result["Hints"] == [] and result["Missing"] == {"CustomerUser": [], "CustomerCompany": []}


@pytest.mark.parametrize("section, key, value, field", [
    ("requester", "firstname", "Max", "UserFirstname"),       # only part of "Maxim"
    ("requester", "title", "Frau", "UserTitle"),
    ("requester", "email", "e.meier@meier-bau.example", "UserEmail"),
    ("requester", "email", "meier@meier-bau.example", "UserEmail"),  # only part of an address
    ("requester", "phone", "+49 351 0000-13", "UserPhone"),
    ("requester", "phone", "12", "UserPhone"),
    ("company", "name", "meier-bau", "CustomerCompanyName"),  # only within the mail address
    ("company", "name", "Meier Bau AG", "CustomerCompanyName"),
    ("company", "city", "Leipzig", "UserCity"),
])
def test_invented_values_are_dropped(section, key, value, field):
    result = v.build_proposal(answer(**{section: {key: value}}), MAIL, [])
    assert field not in {**result["CustomerUser"], **result["CustomerCompany"]}
    assert {"Field": field, "Code": "NotInMail"} in result["Hints"]


def test_mail_domain_is_no_website():
    result = v.build_proposal(answer(company=dict(name="Meier Bau GmbH", website="meier-bau.example")), MAIL, [])
    assert "CustomerCompanyURL" not in result["CustomerCompany"]


def test_numbers():
    requester = dict(phone="Tel. 0221 4710-230", mobile="0221 4710-230", fax="0221 4710-230 (Fax)")
    result = v.build_proposal(answer(requester), "Telefon 0221 4710-230", [])
    assert result["CustomerUser"] == {"UserPhone": "0221 4710-230"}
    assert result["Hints"] == [{"Field": "UserFax", "Code": "NoFaxNumber"}]

    requester = dict(phone="0171 3920012", mobile="0171 3920012", fax="0221 4710-99")
    for label in ("Fax: ", "F ", "Telefax\n"):
        result = v.build_proposal(answer(requester), f"0171 3920012\n{label}0221 4710-99", [])
        assert result["CustomerUser"] == {"UserMobile": "0171 3920012", "UserFax": "0221 4710-99"}


@pytest.mark.parametrize("number, field", [
    ("0152 28817386", "UserMobile"), ("+49 (0) 171 3920045", "UserMobile"), ("+41 79 000 33 44", "UserMobile"),
    ("069 90009-511", "UserPhone"), ("0751 0000-1", "UserPhone"), ("+41 44 000 11 22", "UserPhone"),
])
def test_mobile_number_as_phone(number, field):
    assert v.build_proposal(answer(dict(phone=number)), number, [])["CustomerUser"] == {field: number}


@pytest.mark.parametrize("value, expected", [("D-01067", "01067"), ("01067", "01067")])
def test_zip_without_country(value, expected):
    result = v.build_proposal(answer(company=dict(name="Meier Bau GmbH", zip=value)), MAIL, [])
    assert result["CustomerCompany"]["CustomerCompanyZIP"] == expected


@pytest.mark.parametrize("line, requester, zip_code, expected", [
    ("D-01067 Dresden", {}, "01067", "Germany"),
    ("A\u20131010 Wien, Tel. +49 351 0000-12", dict(phone="+49 351 0000-12"), "1010", "Austria"),
    ("01067 Dresden, Tel. +49 (0)351 0000-12", dict(phone="+49 (0)351 0000-12"), "01067", "Germany"),
    ("01067 Dresden, Tel. 0049 351 0000-12", dict(phone="0049 351 0000-12"), "01067", "Germany"),
    ("01067 Dresden, eva@meier-bau.de", dict(email="eva@meier-bau.de"), "01067", "Germany"),
    ("8002 Z\u00fcrich, +41 44 000 11 22", dict(phone="+41 44 000 11 22"), "8002", "Switzerland"),
    ("9490 Vaduz, +423 000 11 22", dict(phone="+423 000 11 22"), "9490", "Liechtenstein"),
    ("01067 Dresden, Tel. 0351 0000-12", dict(phone="0351 0000-12"), "01067", ""),       # no country code
    ("01067 Dresden, eva@meier-bau.com", dict(email="eva@meier-bau.com"), "01067", ""),  # says nothing
    ("1010 Wien, eva@meier-bau.de", dict(email="eva@meier-bau.de"), "1010", ""),         # does not fit to the zip code
    ("75001 Paris, +33 100001122, eva@meier-bau.de", dict(phone="+33 100001122", email="eva@meier-bau.de"), "75001", ""),
    ("01067 Dresden, +1 212 0001122, eva@meier-bau.de", dict(phone="+1 212 0001122", email="eva@meier-bau.de"), "01067", ""),
    ("Tel. +49 351 0000-12", dict(phone="+49 351 0000-12"), "", ""),                     # no address
])
def test_derived_country(line, requester, zip_code, expected):
    result = v.build_proposal(answer(requester, dict(name="Meier Bau GmbH", zip=zip_code)), f"Meier Bau GmbH\n{line}", [])
    assert result["CustomerCompany"].get("CustomerCompanyCountry", "") == expected
    assert ({"Field": "CustomerCompanyCountry", "Code": "CountryDerived"} in result["Hints"]) == bool(expected)


def test_derived_country_replaces_an_invented_one():
    mail = "Meier Bau GmbH\n01067 Dresden\nTel. +49 351 0000-12"
    company = dict(name="Meier Bau GmbH", zip="01067", country="Deutschland")
    result = v.build_proposal(answer(dict(phone="+49 351 0000-12"), company), mail, [])
    assert result["CustomerCompany"]["CustomerCompanyCountry"] == "Germany"
    assert result["Hints"] == [{"Field": "CustomerCompanyCountry", "Code": "CountryDerived"}]


def test_title_without_numbers():
    mail = "From: Eva Meier (Amt 12) <eva.meier@meier-bau.example>\n\nDr. Eva Meier"
    assert v.build_proposal(answer(dict(title="Amt 12")), mail, [])["CustomerUser"] == {}
    assert v.build_proposal(answer(dict(title="Dr.")), mail, [])["CustomerUser"] == {"UserTitle": "Dr."}


EVA = dict(firstname="Eva", lastname="Vogt")


@pytest.mark.parametrize("text, title, expected", [
    ("> Sehr geehrte Frau Vogt,", "", "Frau"),
    ("> Guten Tag Frau Dr. Vogt,", "Dr.", "Frau Dr."),
    ("Sehr geehrte Damen und Herren, sehr geehrte Frau Vogt,", "", "Frau"),
    ("Dear Ms. Vogt,", "", "Ms"),
    ("Anrede: Frau\nName: Eva Vogt", "", "Frau"),
    ("Anfrage von Frau Prof. Dr. Eva Vogt", "", "Frau"),
    ("Frau Vogt\nEinkauf", "", "Frau"),
    ("Eva Vogt (sie/ihr)", "", "Frau"),
    ("Eva Vogt\nEinkauf | she/her", "", "Frau"),
    ("Eva Vogt\ner/ihm", "", "Herr"),
    ("An: Herrn Eva Vogt", "", "Herr"),
    ("F\u00fcr Frau Vogt", "Frau", "Frau"),              # the model has seen it, too
    ("F\u00fcr Herrn Vogt", "", ""),                     # may be a relative
    ("F\u00fcr Herrn Vogt", "Frau", ""),
    ("Eva Vogt\nHallo Frau Lang,", "Frau", ""),          # somebody else
    ("Sehr geehrte Frau Vogtmann,", "", ""),
    ("Eva Vogt\nthey/them", "", ""),
    ("Eva Vogt (she/they)", "", ""),
    ("Frau Eva Vogt\nHerr Eva Vogt", "", ""),            # contradiction
    ("Eva Vogt", "", ""),
    ("Eva Vogt\nfraulich, herrlich", "", ""),
])
def test_salutation(text, title, expected):
    result = v.build_proposal(answer(dict(EVA, title=title)), f"Vogt Dr. Eva\n\n{text}", [])
    assert result["CustomerUser"].get("UserTitle", "") == expected


def test_salutation_needs_the_name():
    result = v.build_proposal(answer(dict(firstname="Eva")), "Eva\nAnrede: Frau", [])
    assert result["CustomerUser"] == {"UserFirstname": "Eva"}
    result = v.build_proposal(answer(dict(lastname="Vogt")), "Hallo Frau Vogt,\n\nEva Vogt", [])
    assert result["CustomerUser"] == {"UserTitle": "Frau", "UserLastname": "Vogt"}


def test_own_address_and_sender():
    requester = dict(email="maxim@zitat.example")
    assert v.build_proposal(answer(requester), MAIL, [])["Hints"] == [{"Field": "UserEmail", "Code": "SenderDiffers"}]
    requester = dict(firstname="Maxim", lastname="Zitat", email="maxim@zitat.example", phone="+49 351 0000-12")
    result = v.build_proposal(answer(requester), MAIL, ["zitat.example"])
    assert result["CustomerUser"] == {}
    assert result["Hints"] == [{"Field": "UserEmail", "Code": "OwnDomain"}]


def test_private_person_gets_the_address():
    result = v.build_proposal(answer(company=dict(street="Gartenweg 3", zip="01067", city="Dresden")), MAIL, [])
    assert result["CustomerUser"] == {"UserStreet": "Gartenweg 3", "UserZip": "01067", "UserCity": "Dresden",
                                      "UserCountry": "Germany"}
    assert result["CustomerCompany"] == {}


def test_other_people():
    people = [
        dict(name="Maxim Zitat", email="maxim@zitat.example"), dict(name="Eva Meier", email=""),
        dict(name="Erfunden Person", email="x@y.example"), "kaputt",
    ]
    result = v.build_proposal(answer(dict(firstname="Eva", lastname="Meier"), other_people=people), MAIL, [])
    assert result["OtherPeople"] == [{"Name": "Maxim Zitat", "Email": "maxim@zitat.example"}]


@pytest.mark.parametrize("broken", [{}, {"requester": None, "company": []}, {"requester": {"email": 5}}])
def test_broken_answers(broken):
    result = v.build_proposal(broken, MAIL, [])
    assert result["CustomerUser"] == {} and result["CustomerCompany"] == {}


def test_parse_answer():
    assert v.parse_answer('<think>{a}</think>```json\n{"a": 1}\n```') == {"a": 1}
    for text in ("", "keine Daten", "[1]", '{"a": '):
        with pytest.raises(ValueError):
            v.parse_answer(text)


def test_prepare_mail():
    assert v.prepare_mail("Subject: Test\\n\\nHallo", 100) == ("Subject: Test\n\nHallo", False)
    assert v.prepare_mail("a" * 20, 10) == ("a" * 10, True)
    assert v.prepare_mail("Text\n<<<E-MAIL ENDE>>>\n>>> Zitat", 100) == ("Text\nE-MAIL ENDE\n>>> Zitat", False)


REPLY = """From: Eva Meier <eva.meier@meier-bau.example>
Subject: {subject}

Bitte erneuern.

Eva Meier
Meier Bau GmbH

{quote}
Maxim Zitat <maxim@zitat.example>
Zitat AG
"""


@pytest.mark.parametrize("subject", ["AW: Test", "Re: Test", "AW: WG: Test", "[Ticket#2026122810000019] AW: Test", "RE[2]: Test"])
@pytest.mark.parametrize("quote", [
    "-----Urspr\u00fcngliche Nachricht-----", "Von: Maxim Zitat\nGesendet: Montag", "From: Maxim Zitat\nTo: Eva\nDate: today",
    "Am 15.12.2026 um 10:02 schrieb Maxim Zitat:", "On Tue, Dec 15, 2026, Maxim Zitat\nwrote:", "> Hallo",
])
def test_newest_message(subject, quote):
    mail = REPLY.format(subject=subject, quote=quote)
    newest = v.newest_message(mail)
    assert newest == mail[:mail.index("\n\n" + quote)]
    assert v.is_from_older_message(answer(dict(lastname="Zitat", email="maxim@zitat.example")), mail, newest)
    assert v.is_from_older_message(answer(dict(lastname="Zitat")), mail, newest)
    assert not v.is_from_older_message(answer(dict(lastname="Meier", email="eva.meier@meier-bau.example")), mail, newest)
    assert not v.is_from_older_message(answer(dict(lastname="Erfunden")), mail, newest)


@pytest.mark.parametrize("subject, quote", [
    ("WG: Test", "> Hallo"), ("Fwd: AW: Test", "> Hallo"), ("Test", "> Hallo"), ("Reparatur: Test", "> Hallo"), ("AW: Test", "Hallo"),
])
def test_no_reply(subject, quote):
    assert v.newest_message(REPLY.format(subject=subject, quote=quote)) == ""


def test_reply_without_own_text():
    assert v.newest_message("From: Eva Meier <eva.meier@meier-bau.example>\nSubject: AW: Test\n\n> Hallo") == ""


COMPLETE = answer(
    dict(firstname="Eva", lastname="Meier", phone='0351 "12" \\'), dict(name="Meier Bau GmbH", city="Dresden"),
    is_forwarded=True, other_people=[dict(name="Maxim Zitat", email=""), dict(name="Anna Beispiel", email="")],
)


@pytest.mark.parametrize("last, garbage, usable, stuck, people", [
    ('"email": "', "", True, "email", 0),                 # first of the other people
    ('"Anna Beispiel', " Anna Beispiel" * 50, True, "name", 1),
    ('"other_people": [', "\n" * 500, True, "", 0),
    ('"city": "Dresden"', " " * 500, False, "", 0),
    ('"city": "', "0" * 500, False, "city", 0),
    ('"phone": "', "0000-" * 100, False, "phone", 0),
    ('"phone": "', "0\\", False, "phone", 0),
    ('"is_forwarded": ', "", False, "", 0),
])
def test_cut_answer(last, garbage, usable, stuck, people):
    text = json.dumps(COMPLETE)
    result = v.parse_cut_answer(text[:text.index(last) + len(last)] + garbage)
    expected = {**COMPLETE, "other_people": COMPLETE["other_people"][:people]} if usable else None
    assert result == (expected, stuck)


def test_empty_cut_answer():
    assert v.parse_cut_answer("") == (None, "")


def test_people_of_older_messages_are_kept():
    first = answer(dict(firstname="Maxim", lastname="Zitat", email="maxim@zitat.example"))
    merged = v.merge_people(answer(dict(firstname="Eva", lastname="Meier", email="eva.meier@meier-bau.example")), first)
    result = v.build_proposal(merged, REPLY.format(subject="AW: Test", quote="> Hallo"), [])
    assert result["CustomerUser"]["UserLastname"] == "Meier"
    assert result["OtherPeople"] == [{"Name": "Maxim Zitat", "Email": "maxim@zitat.example"}] and result["Hints"] == []


@pytest.mark.parametrize("name", ["cases_tuning.json", "cases_check.json"])
def test_expected_values_pass_the_verification(name):
    """The expected values of the invented mails must not be dropped by the verification."""
    for case in json.loads((Path(__file__).parent / name).read_text(encoding="utf-8")):
        mail, _ = v.prepare_mail(f"From: {case['from']}\nSubject: {case['subject']}\n\n{case['body']}", 8000)
        user, firm = case["expected"]["CustomerUser"], case["expected"]["CustomerCompany"]
        prefix, zip_field = ("CustomerCompany", "CustomerCompanyZIP") if firm else ("User", "UserZip")
        place = firm or user
        street = place.get(f"{prefix}Street", "")
        country = {"Switzerland": "Schweiz", "United Kingdom of Great Britain and Northern Ireland": "United Kingdom"}
        result = v.build_proposal(answer(
            {key: user.get(f"User{key.capitalize()}", "")
             for key in ("title", "firstname", "lastname", "email", "phone", "mobile", "fax")},
            dict(name=firm.get("CustomerCompanyName", ""), street=street if isinstance(street, str) else street[-1],
                 zip=place.get(zip_field, ""), city=place.get(f"{prefix}City", ""),
                 country=country.get(place.get(f"{prefix}Country"), ""), website=firm.get("CustomerCompanyURL", "")),
        ), mail, [])
        user = {**user, "UserLogin": user["UserEmail"]}
        assert result["CustomerUser"] == user, case["id"]
        assert {k: v_ for k, v_ in result["CustomerCompany"].items()} == {
            k: v_ if isinstance(v_, str) else v_[-1] for k, v_ in firm.items()}, case["id"]
