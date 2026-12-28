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

from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from src.llm_embedding_utils import get_model

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "system_de.txt").read_text(encoding="utf-8")


def _strings(*names: str) -> dict:
    # Without a limit the model may get stuck in endless repetitions, mostly of invented numbers.
    # Cut values do not matter: verification.py drops everything which is not part of the mail.
    return {
        "type": "object",
        "properties": {
            name: {"type": "string", "maxLength": 40 if name in ("phone", "mobile", "fax", "zip") else 120}
            for name in names
        },
        "required": list(names),
        "additionalProperties": False,
    }


def _answer_schema(without: set[str]) -> dict:
    """The language model must answer in this form. Unknown values are empty strings."""

    requester = ("title", "firstname", "lastname", "email", "phone", "mobile", "fax")
    company = ("name", "street", "zip", "city", "country", "website")
    return {
        "type": "object",
        "properties": {
            "is_forwarded": {"type": "boolean"},
            "requester": _strings(*(name for name in requester if name not in without)),
            "company": _strings(*(name for name in company if name not in without)),
            "other_people": {"type": "array", "maxItems": 10, "items": _strings("name", "email")},
        },
        "required": ["is_forwarded", "requester", "company", "other_people"],
        "additionalProperties": False,
    }


def ask_model(mail: str, own_domains: list[str], temperature: float = 0, without: set[str] = frozenset()) -> str:
    """Sends the mail to the configured language model and returns its raw answer.

    The fields in "without" are not asked for.
    """

    system = SYSTEM_PROMPT
    if own_domains:
        system += (
            "\nEIGENE ORGANISATION\n"
            "Personen und Firmendaten zu diesen Domains gehören zum Support selbst und werden nie eingetragen: "
            + ", ".join(own_domains) + "\n"
        )

    model = get_model().bind(
        temperature=temperature,
        max_tokens=1500,
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "extract_customer_user", "strict": True, "schema": _answer_schema(without)},
        },
    )
    return model.invoke([
        SystemMessage(content=system),
        HumanMessage(content=f"<<<E-MAIL ANFANG>>>\n{mail}\n<<<E-MAIL ENDE>>>\n\nFülle das Formular aus."),
    ]).content
