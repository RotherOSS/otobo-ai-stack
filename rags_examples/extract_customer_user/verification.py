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
Turns the answer of the language model into a checked proposal for OTOBO.

Language models can invent values. Therefore every value has to be found in the mail,
otherwise it is dropped. This module has no dependencies and never logs anything.
"""

import json
import re
from email.utils import parseaddr

EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)

# Mobile numbers of Germany, Austria and Switzerland. Without the country code only German ones
# are recognized, as 069 for example is Frankfurt in Germany.
MOBILE = re.compile(r"(?:(?:00)?49|0)1[567]|(?:00)?436[5-9]|(?:00)?417[5-9]")
# "D-50667" is the old way to write the country in front of the zip code.
ZIP_COUNTRY = re.compile(r"^(?:D|DE|A|AT|CH|FL|LI|L|LU|B|BE|NL|F|FR|I|IT|PL|CZ|DK)\s?[-\u2013]\s?(?=\d)", re.IGNORECASE)
FAX_LABEL = re.compile(r"fax|\bf\s*[.:]?\s*(?=[+(\d])", re.IGNORECASE)

# OTOBO stores the English names from Kernel::System::ReferenceData.
COUNTRIES = {
    "Germany": ("deutschland", "germany", "allemagne"),
    "Austria": ("österreich", "oesterreich", "austria"),
    "Switzerland": ("schweiz", "switzerland", "suisse", "svizzera"),
    "Liechtenstein": ("liechtenstein",),
    "Luxembourg": ("luxemburg", "luxembourg"),
    "Netherlands (Kingdom of the)": ("niederlande", "netherlands", "the netherlands", "nederland"),
    "Belgium": ("belgien", "belgium", "belgique", "belgië"),
    "France": ("frankreich", "france"),
    "Italy": ("italien", "italy", "italia"),
    "Spain": ("spanien", "spain", "españa"),
    "Poland": ("polen", "poland", "polska"),
    "Czechia": ("tschechien", "czechia", "czech republic"),
    "Denmark": ("dänemark", "denmark", "danmark"),
    "Sweden": ("schweden", "sweden", "sverige"),
    "Hungary": ("ungarn", "hungary"),
    "United Kingdom of Great Britain and Northern Ireland": (
        "großbritannien", "vereinigtes königreich", "united kingdom", "uk", "great britain", "england",
    ),
    "United States of America": ("usa", "united states", "united states of america", "vereinigte staaten"),
}

REQUIRED = {
    "CustomerUser": ("UserFirstname", "UserLastname", "UserEmail"),
    "CustomerCompany": ("CustomerCompanyName",),
}


def prepare_mail(text: str, limit: int) -> tuple[str, bool]:
    """Returns the mail with clean line breaks and whether it had to be shortened."""

    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")

    # Kernel::System::OtoboAI joins subject and body with a literal \n\n
    text = re.sub(r"\A(Subject: [^\n]*?)\\n\\n", r"\1\n\n", text)

    # the mail must not be able to close the frame which chains.py puts around it
    text = re.sub(r"<<<|>>>(?=\s*$)", "", text, flags=re.MULTILINE)

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit], len(text) > limit


def parse_answer(answer: str) -> dict:
    """Reads the JSON object from the answer. Raises ValueError if there is none."""

    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL)
    start, end = answer.find("{"), answer.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object")
    data = json.loads(answer[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("no JSON object")
    return data


def build_proposal(answer: dict, mail: str, own_domains: list[str], truncated: bool = False) -> dict:
    """Checks the values and returns them under the field names of OTOBO."""

    requester = _section(answer, "requester")
    company = _section(answer, "company")
    hints = []
    if truncated:
        hints.append({"Field": "", "Code": "MailTruncated"})

    def checked(field: str, value: str, found: bool, code: str = "NotInMail") -> str:
        if value and not found:
            hints.append({"Field": field, "Code": code})
            return ""
        return value

    # Company names, streets and cities do not count if they only occur within an address or a link.
    prose = URL.sub(" ", EMAIL.sub(" ", mail))
    addresses = {address.casefold() for address in EMAIL.findall(mail)}

    email = checked("UserEmail", requester["email"], requester["email"].casefold() in addresses)
    if email and _domain_is_own(email, own_domains):
        email = checked("UserEmail", email, False, "OwnDomain")

        # The other values belong to the same person of the own organization.
        requester = dict.fromkeys(requester, "")

    # Numbers are part of offices or departments, not of titles.
    title = "" if re.search(r"\d", requester["title"]) else requester["title"]

    user = {
        "UserTitle": checked("UserTitle", title, _contains(prose, title)),
        "UserFirstname": checked("UserFirstname", requester["firstname"], _contains(mail, requester["firstname"])),
        "UserLastname": checked("UserLastname", requester["lastname"], _contains(mail, requester["lastname"])),
        "UserEmail": email,
        "UserLogin": email,
    }
    for field, key in (("UserPhone", "phone"), ("UserMobile", "mobile"), ("UserFax", "fax")):
        number = _number(requester[key])
        user[field] = checked(field, number, _contains_number(mail, number))

    # Language models like to repeat the phone number as fax or mobile number.
    if user["UserFax"] and not _is_fax(mail, user["UserFax"]):
        user["UserFax"] = checked("UserFax", user["UserFax"], False, "NoFaxNumber")
    if _digits(user["UserPhone"]) == _digits(user["UserMobile"]):
        user["UserMobile"] = ""
    if not user["UserMobile"] and MOBILE.match(_digits(user["UserPhone"])):
        user["UserMobile"], user["UserPhone"] = user["UserPhone"], ""

    name = checked("CustomerCompanyName", company["name"], _contains(prose, company["name"]))

    # The address belongs to the company. Without a company it is the address of the person.
    prefix, zip_field = ("CustomerCompany", "CustomerCompanyZIP") if name else ("User", "UserZip")
    country = _country(company["country"]) if _contains(prose, company["country"]) else ""
    address = {
        f"{prefix}Street": checked(f"{prefix}Street", company["street"], _contains(prose, company["street"])),
        zip_field: ZIP_COUNTRY.sub("", checked(zip_field, company["zip"], _contains(prose, company["zip"]))),
        f"{prefix}City": checked(f"{prefix}City", company["city"], _contains(prose, company["city"])),
        f"{prefix}Country": country or checked(f"{prefix}Country", company["country"], False),
    }
    firm = {}
    if name:
        website = company["website"]
        firm = {
            "CustomerCompanyName": name,
            **address,
            "CustomerCompanyURL": checked("CustomerCompanyURL", website, _contains_url(mail, website)),
        }
    else:
        user.update(address)

    # A forwarded mail has another sender. In all other cases the agent should have a look.
    sender = _sender(mail)
    if email and sender and email.casefold() != sender.casefold():
        hints.append({"Field": "UserEmail", "Code": "SenderDiffers"})

    user = {field: value for field, value in user.items() if value}
    firm = {field: value for field, value in firm.items() if value}

    return {
        "Version": 1,
        "CustomerUser": user,
        "CustomerCompany": firm,
        "Missing": {
            "CustomerUser": [field for field in REQUIRED["CustomerUser"] if field not in user],
            "CustomerCompany": [field for field in REQUIRED["CustomerCompany"] if field not in firm],
        },
        "IsForwarded": answer.get("is_forwarded") is True,
        "OtherPeople": _other_people(answer, mail, addresses, user, own_domains),
        "Hints": hints,
    }


def _section(answer: dict, name: str) -> dict:
    keys = {
        "requester": ("title", "firstname", "lastname", "email", "phone", "mobile", "fax"),
        "company": ("name", "street", "zip", "city", "country", "website"),
    }[name]
    section = answer.get(name)
    if not isinstance(section, dict):
        section = {}
    return {key: _clean(section.get(key)) for key in keys}


def _clean(value) -> str:
    if not isinstance(value, str):
        return ""
    # the database columns of OTOBO hold 200 characters or more
    return re.sub(r"\s+", " ", value).strip(" ,;|<>")[:200]


def _normalize(text: str) -> str:
    # quoted lines start with ">", formatting characters are irrelevant
    text = re.sub(r"^[> ]+", "", text, flags=re.MULTILINE)
    return re.sub(r"[\s*_]+", " ", text).casefold()


def _contains(text: str, value: str) -> bool:
    if not value:
        return False
    pattern = r"(?<![^\W_])" + re.escape(_normalize(value).strip()) + r"(?![^\W_])"
    return re.search(pattern, _normalize(text)) is not None


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text.replace("(0)", ""))


def _contains_number(text: str, value: str) -> bool:
    digits = _digits(value)
    return len(digits) >= 5 and any(digits in _digits(line) for line in text.split("\n"))


def _number(value: str) -> str:
    # removes labels such as "Tel." or "(Fax)"
    match = re.search(r"[+(]?\d[\d\s()/.\u2013-]*\d", value)
    return match[0] if match else value


def _is_fax(text: str, value: str) -> bool:
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if _digits(value) in _digits(line):
            # the label may stand in the line above the number
            if FAX_LABEL.search(line) or (index and re.search(r"fax\W*$", lines[index - 1], re.IGNORECASE)):
                return True
    return False


def _contains_url(text: str, value: str) -> bool:
    bare = re.sub(r"^https?://", "", value.casefold()).rstrip("/")
    if not bare or "@" in bare:
        return False
    # the domain of a mail address is not a website
    return _contains(EMAIL.sub(" ", text), bare)


def _country(value: str) -> str:
    value = value.casefold()
    return next((name for name, spellings in COUNTRIES.items() if value in spellings), "")


def _domain_is_own(email: str, own_domains: list[str]) -> bool:
    domain = email.casefold().rpartition("@")[2]
    return any(domain == own or domain.endswith("." + own) for own in own_domains)


def _sender(mail: str) -> str:
    match = re.match(r"(?:[^\n]+\n)*?From: ([^\n]*)", mail)
    if not match:
        return ""
    found = EMAIL.search(parseaddr(match[1])[1]) or EMAIL.search(match[1])
    return found[0] if found else ""


def _other_people(answer: dict, mail: str, addresses: set, user: dict, own_domains: list[str]) -> list[dict]:
    people = answer.get("other_people")
    result = []
    requester = _normalize(f"{user.get('UserFirstname', '')} {user.get('UserLastname', '')}").strip()
    for person in people if isinstance(people, list) else []:
        if not isinstance(person, dict):
            continue
        name, email = _clean(person.get("name")), _clean(person.get("email"))
        if email.casefold() not in addresses:
            email = ""
        if not _contains(mail, name):
            name = ""
        if not name and not email:
            continue
        if email and _domain_is_own(email, own_domains):
            continue
        if _normalize(name).strip() == requester or email.casefold() == user.get("UserEmail", "-").casefold():
            continue
        entry = {"Name": name, "Email": email}
        if entry not in result:
            result.append(entry)
    return result[:10]
