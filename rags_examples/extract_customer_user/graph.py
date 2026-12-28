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

#  Contact data: proposes OTOBO customer and customer user fields from a mail
#
#  Mails contain personal data. This flow therefore
#    - neither reads from nor writes to the vector store or the database,
#    - never logs the mail, the answer or the values,
#    - does not report to Langfuse and refuses to start if LangSmith tracing is active.

import json
import os

from langgraph.graph import END, START, StateGraph
from langsmith.utils import tracing_is_enabled
from loguru import logger
from openai import LengthFinishReasonError
from typing_extensions import TypedDict

from src.utils import relative_import

ask_model = relative_import("chains", file=__file__).ask_model
verification = relative_import("verification", file=__file__)

if tracing_is_enabled():
    # register_rags() skips flows which raise an ImportError
    raise ImportError("extract_customer_user is not available while LangSmith tracing is active")

# Domains of the own organization, comma separated. Their addresses are never proposed.
OWN_DOMAINS = [
    domain.strip().lower().lstrip("@")
    for domain in os.getenv("OTOBO_AI_EXTRACT_CUSTOMER_USER_OWN_DOMAINS", "").split(",")
    if domain.strip()
]

# Longer mails are cut. The value has to fit into the context window of the language model.
MAX_CHARACTERS = int(os.getenv("OTOBO_AI_EXTRACT_CUSTOMER_USER_MAX_CHARACTERS", "8000"))

ATTEMPTS = 3


class GraphState(TypedDict):
    question: str
    generation: str | None


# Only this part leaves the flow, the mail is not sent back
class OutputState(TypedDict):
    generation: str | None


def get_answer(mail: str) -> tuple[dict | None, str]:
    """Returns the answer of the model, or None and the reason."""

    code = "EmptyMail"
    stuck_fields = set()
    for attempt in range(ATTEMPTS if mail else 0):
        # The messages of the exceptions may contain parts of the mail. Therefore only their type is
        # logged, and the new exception is raised outside of the except block.
        unreachable = None
        cut_answer = None
        try:
            # The first attempt is reproducible. Repeating it unchanged would give the same answer again.
            return verification.parse_answer(ask_model(mail, OWN_DOMAINS, 0.3 * attempt, stuck_fields)), ""
        except LengthFinishReasonError as error:
            code = "AnswerTooLong"
            cut_answer = error.completion.choices[0].message.content or ""
        except ValueError:
            code = "InvalidAnswer"
        except Exception as error:
            unreachable = type(error).__name__

        if unreachable:
            logger.error(f"extract_customer_user: language model failed ({unreachable})")
            raise RuntimeError(f"extract_customer_user: language model failed ({unreachable})")

        # Sometimes the model repeats itself endlessly within one field, mostly if the mail does not contain the value.
        # Everything before is usable. If something is still missing, the model is asked again without this field.
        if cut_answer is not None:
            answer, stuck_field = verification.parse_cut_answer(cut_answer)
            place = stuck_field or "no field"
            if answer is not None:
                logger.info(f"extract_customer_user: answer too long ({place}), but person and company are complete")
                return answer, ""
            if stuck_field:
                stuck_fields.add(stuck_field)
            logger.warning(f"extract_customer_user: answer too long ({place})")
        logger.warning(f"extract_customer_user: attempt {attempt + 1} without usable answer ({code})")

    return None, code


def extract(state: GraphState):
    mail, truncated = verification.prepare_mail(state["question"], MAX_CHARACTERS)
    answer, code = get_answer(mail)

    # Language models sometimes mix up the author of a reply with the author of an older message below it.
    # Then the reply is evaluated without the older messages.
    newest = verification.newest_message(mail)
    if answer is not None and newest and verification.is_from_older_message(answer, mail, newest):
        logger.info("extract_customer_user: person of an older message, evaluating the newest message only")
        first_answer = answer
        answer, code = get_answer(newest)
        if answer is not None:
            answer = verification.merge_people(answer, first_answer)

    if answer is None:
        logger.error(f"extract_customer_user: no result ({code})")
        return {"generation": json.dumps({"Version": 1, "Error": code})}

    proposal = verification.build_proposal(answer, mail, OWN_DOMAINS, truncated)
    logger.info(
        f"extract_customer_user: {len(proposal['CustomerUser'])} user fields, "
        f"{len(proposal['CustomerCompany'])} company fields, {len(proposal['Hints'])} hints"
    )
    return {"generation": json.dumps(proposal, ensure_ascii=False)}


workflow = StateGraph(GraphState, output=OutputState)
workflow.add_node("extract", extract)
workflow.add_edge(START, "extract")
workflow.add_edge("extract", END)


class GraphWithoutCallbacks:
    """register_rags() attaches the Langfuse callback by with_config(). It is ignored here."""

    def __init__(self, compiled):
        self.compiled = compiled

    def with_config(self, *_args, **_kwargs):
        return self.compiled


graph = GraphWithoutCallbacks(workflow.compile())
