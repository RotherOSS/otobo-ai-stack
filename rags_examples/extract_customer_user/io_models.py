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

from typing import Optional

from pydantic import BaseModel


# Input format. "question" holds the mail as plain text:
#
#   From: Jane Doe <jane.doe@example.com>
#   Subject: ...
#
#   Body
#
# The From line is optional, but the result is better with it.
class RAGInput(BaseModel):
    question: str
    do_scoring: Optional[bool] = False  # sent by OTOBO, has no effect here


# Output format. "generation" holds the result as a JSON string, see README.md.
# The mail itself is not returned.
class RAGOutput(BaseModel):
    generation: Optional[str] = None
    score: Optional[str] = None
