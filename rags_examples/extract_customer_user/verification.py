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
otherwise it is dropped. Only the country and the salutation may be derived, by fixed rules and
not by the model. This module has no dependencies and never logs anything.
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

# Written forms of the salutation. "Herrn" is the accusative of "Herr".
SALUTATIONS = {
    "frau": "Frau", "ms": "Ms", "mrs": "Mrs", "miss": "Ms",
    "herr": "Herr", "herrn": "Herr", "mr": "Mr",
}
FEMALE = ("Frau", "Ms", "Mrs")
SALUTATION = r"\b(?P<salutation>" + "|".join(SALUTATIONS) + r")\b\.?"
GREETING = re.compile(
    r"\b(?:geehrte[rs]?|liebe[rs]?|hallo|guten (?:tag|morgen|abend)|grüß (?:gott|sie)|dear|hello|hi)[, ]*$"
)
PRONOUNS = {"Frau": re.compile(r"\b(?:sie ?/ ?ihr|she ?/ ?her)\b"), "Herr": re.compile(r"\b(?:er ?/ ?(?:ihm|ihn|sein)|he ?/ ?him)\b")}

# Subject of a reply, also behind a ticket number in brackets. The first prefix counts: "WG: AW: ..." is forwarded.
REPLY = re.compile(r"Subject: *(?:\[[^\]\n]*\] *)*(?:AW|Antw|Antwort|RE|SV) *(?:\[\d+\])? *:", re.IGNORECASE)
# Beginning of an older message below a reply
QUOTE = re.compile(
    r"^(?:"
    r"-{2,} ?(?:Ursprüngliche Nachricht|Original Message|Original-Nachricht) ?-{2,}"
    r"|\*?(?:Von|From):[^\n]*\n(?:[^\n]*\n){0,3}?\*?(?:Gesendet|Datum|Sent|Date):"
    r"|(?:Am|On) [^\n]*(?:\n[^\n]*)?\b(?:schrieb|wrote)\b[^\n]*: *$"
    r"|>"
    r")",
    re.MULTILINE | re.IGNORECASE,
)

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

# Evidence for the country, if it is not part of the mail: country code of the phone numbers, top level domain,
# old prefix of the zip code, and the form which the zip code must have.
COUNTRY_EVIDENCE = {
    "Germany": ("49", "de", ("D", "DE"), r"\d{5}"),
    "Austria": ("43", "at", ("A", "AT"), r"\d{4}"),
    "Switzerland": ("41", "ch", ("CH",), r"\d{4}"),
    "Liechtenstein": ("423", "li", ("FL", "LI"), r"\d{4}"),
    "Luxembourg": ("352", "lu", ("L", "LU"), r"\d{4}"),
    "Netherlands (Kingdom of the)": ("31", "nl", ("NL",), r"\d{4} ?[A-Z]{2}"),
    "Belgium": ("32", "be", ("B", "BE"), r"\d{4}"),
    "France": ("33", "fr", ("F", "FR"), r"\d{5}"),
    "Italy": ("39", "it", ("I", "IT"), r"\d{5}"),
    "Spain": ("34", "es", (), r"\d{5}"),
    "Poland": ("48", "pl", ("PL",), r"\d{2}-\d{3}"),
    "Czechia": ("420", "cz", ("CZ",), r"\d{3} ?\d{2}"),
    "Denmark": ("45", "dk", ("DK",), r"\d{4}"),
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


def parse_cut_answer(answer: str) -> tuple[dict | None, str]:
    """Reads an answer which was cut at the maximum length because the model got stuck.

    Returns the answer if person and company are complete, otherwise None. The second value is the name of the
    field in which the model got stuck, or an empty string.
    """

    def section(name: str):
        match = re.search(rf'"{name}"\s*:\s*(?={{)', answer)
        if not match:
            return None
        try:
            return json.JSONDecoder().raw_decode(answer, match.end())[0]
        except ValueError:
            return None

    # The last field has an opening quotation mark, but no closing one.
    stuck = re.search(r'"(\w+)"\s*:\s*"(?:[^"\\]|\\.)*\\?\Z', answer)
    requester, company = section("requester"), section("company")
    data = None
    if requester is not None and company is not None:
        data = {
            "is_forwarded": re.search(r'"is_forwarded"\s*:\s*true', answer) is not None,
            "requester": requester,
            "company": company,
            "other_people": _complete_people(answer),
        }
    return data, stuck[1] if stuck else ""


def _complete_people(answer: str) -> list[dict]:
    match = re.search(r'"other_people"\s*:\s*\[', answer)
    people = []
    position = match.end() if match else len(answer)
    while person := re.compile(r"[\s,]*(?={)").match(answer, position):
        try:
            entry, position = json.JSONDecoder().raw_decode(answer, person.end())
        except ValueError:
            break
        people.append(entry)
    return people


def newest_message(mail: str) -> str:
    """Returns a reply without the older messages below it. Returns an empty string if the mail is no such reply."""

    header, _, body = mail.partition("\n\n")
    quote = QUOTE.search(body)
    if not quote or not any(REPLY.match(line) for line in header.split("\n")):
        return ""
    newest = body[:quote.start()].strip()
    return f"{header}\n\n{newest}" if newest else ""


def is_from_older_message(answer: dict, mail: str, newest: str) -> bool:
    """Tells whether the model took a person from an older message instead of the author of the reply."""

    requester = _section(answer, "requester")
    return any(
        _contains(mail, requester[key]) and not _contains(newest, requester[key])
        for key in ("email", "lastname")
    )


def merge_people(answer: dict, first_answer: dict) -> dict:
    """Keeps the people of the older messages, which are missing in the answer for the newest message."""

    requester = _section(first_answer, "requester")
    people = first_answer.get("other_people")
    return {
        **answer,
        "other_people": [
            {"name": f"{requester['firstname']} {requester['lastname']}".strip(), "email": requester["email"]},
            *(people if isinstance(people, list) else []),
        ],
    }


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
    title = checked("UserTitle", title, _contains(prose, title))
    suggested, academic_title = _split_title(title)
    if any(requester[key] and not _contains(mail, requester[key]) for key in ("firstname", "lastname")):
        salutation = ""
    else:
        salutation = _salutation(prose, requester["firstname"], requester["lastname"], suggested)

    user = {
        "UserTitle": f"{salutation} {academic_title}".strip(),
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
    if not address[f"{prefix}Country"]:
        numbers = [user["UserPhone"], user["UserMobile"], user["UserFax"]]
        address[f"{prefix}Country"] = _derived_country(address[zip_field], prose, numbers, email)
        if address[f"{prefix}Country"]:
            # The model may have invented the same country, one hint is enough.
            hints = [hint for hint in hints if hint["Field"] != f"{prefix}Country"]
            hints.append({"Field": f"{prefix}Country", "Code": "CountryDerived"})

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


def _split_title(title: str) -> tuple[str, str]:
    """Splits "Frau Dr." into salutation and academic title."""

    match = re.match(SALUTATION + r"\s*", title, re.IGNORECASE)
    if not match:
        return "", title
    return SALUTATIONS[match["salutation"].casefold()], title[match.end():]


def _salutation(prose: str, firstname: str, lastname: str, suggested: str) -> str:
    """Returns the salutation of a person if the mail contains clear evidence, otherwise an empty string.

    It is never derived from the first name. "Herr Vogt" alone may be a relative or a colleague with the same name.
    """

    if not lastname:
        return ""

    first, last = (re.escape(_normalize(name).strip()) for name in (firstname, lastname))
    name = re.compile(
        SALUTATION + r" (?:(?:prof|dr|dipl|mag|ing|med|jur|phil|rer|nat|h|c)\b[. -]*)*"
        + (rf"(?P<firstname>{first} )?" if first else "(?P<firstname>)") + last + r"(?!\w)"
    )
    lines = [_normalize(line).strip() for line in prose.split("\n")]
    found = []

    for index, line in enumerate(lines):
        # Contact forms: "Anrede: Frau"
        label = re.match(r"(?:anrede|salutation) ?[:=] ?" + SALUTATION + "$", line)
        if label:
            found.append(SALUTATIONS[label["salutation"]])

        for match in name.finditer(line):
            salutation = SALUTATIONS[match["salutation"]]
            if (
                match["firstname"]
                or match[0] == line
                or GREETING.search(line[:match.start()])
                or (suggested and (salutation in FEMALE) == (suggested in FEMALE))
            ):
                found.append(salutation)

        # Pronouns next to the name or in one of the two lines below it: "Eva Vogt (sie/ihr)"
        if re.search(rf"\b{last}\b", line):
            for salutation, pronouns in PRONOUNS.items():
                if pronouns.search(" ".join(lines[index:index + 3])):
                    found.append(salutation)

    # Contradictions are no evidence.
    return found[0] if len({salutation in FEMALE for salutation in found}) == 1 else ""


def _derived_country(zip_code: str, prose: str, numbers: list[str], email: str) -> str:
    """Returns the country of an address if the evidence is unambiguous, otherwise an empty string."""

    if not zip_code:
        return ""

    # "D-01067" next to the city is the best evidence.
    match = re.search(r"\b([A-Z]{1,2})\s?[-\u2013]\s?" + re.escape(zip_code) + r"\b", prose)
    found = {name for name, evidence in COUNTRY_EVIDENCE.items() if match and match[1] in evidence[2]}

    if not found:
        domain = email.casefold().rpartition(".")[2]
        codes = [re.sub(r"\D", "", number) for number in numbers if re.match(r"\s*\(?\s*(?:\+|00)", number)]
        codes = [code.removeprefix("00") for code in codes]

        # A number or a domain of a country which is not in the list is evidence against the others.
        for code in codes:
            found.add(next((name for name, evidence in COUNTRY_EVIDENCE.items() if code.startswith(evidence[0])), ""))
        found.update(name for name, evidence in COUNTRY_EVIDENCE.items() if domain == evidence[1])

    if len(found) != 1:
        return ""
    name = found.pop()
    return name if name and re.fullmatch(COUNTRY_EVIDENCE[name][3], zip_code) else ""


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
