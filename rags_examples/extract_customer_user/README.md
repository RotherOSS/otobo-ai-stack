# extract_customer_user: contact data from emails

A flow for the OTOBO AI services. It receives the text of an email and returns a checked proposal for the customer and the customer user, with the field names of OTOBO. It neither creates nor changes anything in OTOBO.

The OTOBO package AgentCustomerUserQuickAdd uses this flow to fill in the form for new customers and customer users.

## Privacy

- The flow only contacts the language model which is configured as `OTOBO_AI_LLM_HOST` in the `.env` file. If emails must not leave your data center, this server has to be located there. The flow does not check this.
- The text of the email, the answer of the model and the recognized values are neither stored nor logged. The log only contains the number of recognized fields.
- Nothing is reported to Langfuse, even if it is configured for the other flows. The flow is not loaded if LangSmith tracing is active.
- The logs of the language model server are not part of this flow and have to be checked separately.

## Installation

1. Copy the flow to your folder for RAG definitions, next to `default`:

   ```bash
   cp -r rags_examples/extract_customer_user rags/
   ```

2. Optional: add these settings to the `.env` file.

   ```
   # Domains of your own organization, separated by commas. Their addresses are never proposed.
   OTOBO_AI_EXTRACT_CUSTOMER_USER_OWN_DOMAINS=example.com

   # Longer emails are cut, default is 8000 characters.
   OTOBO_AI_EXTRACT_CUSTOMER_USER_MAX_CHARACTERS=8000
   ```

3. Recreate the service. The other flows are not available for a short time.

   ```bash
   docker compose up --detach --force-recreate rag
   ```

To remove the flow, delete its folder in `rags` and repeat step 3. Other flows, the database and the vector store are not changed.

The model server has to support structured output (`response_format` with a JSON schema), and the context window has to be large enough for the prompt, the email and an answer of up to 1500 tokens.

## Check the Recognition

```bash
docker compose exec rag python src/rags/extract_customer_user/evaluate.py
```

The script sends 21 invented German emails from `tests/` to the service and compares every field with the expected result. "missing" means that an agent has to enter the value. "wrong" is the more important error, because somebody has to notice it.

`cases_tuning.json` was used to tune the prompt. `cases_check.json` is only used as a check, please do not adapt the prompt to these emails.

The checks without a language model are run by `pytest tests/`. pytest is not part of the image.

The answers of a language model may differ, even if the same email is sent again. `--repeat 5` sends every email five times.

21 emails are not enough for a reliable error rate. The result depends on the language model, therefore run the script after changing the model.

## API

`POST /otobo-ai/extract_customer_user/invoke`, with the same authentication as the other flows. From OTOBO:

```perl
my $Result = $Kernel::OM->Get('Kernel::System::OtoboAI')->GetAnswer(
    Question => "From: $From\nSubject: $Subject\n\n$Body",
    RAG      => 'extract_customer_user',
    Persist  => 0,
);
```

The line `From:` is optional, but the result is worse without it. It is missing if `ObjectID` is used instead of `Question`.

`generation` contains JSON as a string:

```json
{
  "Version": 1,
  "CustomerUser": {"UserFirstname": "Jane", "UserLastname": "Doe", "UserEmail": "jane.doe@example.com", "UserLogin": "jane.doe@example.com"},
  "CustomerCompany": {"CustomerCompanyName": "Doe GmbH", "CustomerCompanyCity": "Köln"},
  "Missing": {"CustomerUser": [], "CustomerCompany": []},
  "IsForwarded": false,
  "OtherPeople": [{"Name": "John Roe", "Email": "john.roe@example.com"}],
  "Hints": [{"Field": "UserPhone", "Code": "NotInMail"}]
}
```

In a reply, the model sometimes returns the author of an older message below it. In this case the flow asks the model again, only with the newest message. Forwarded emails are recognized by their subject and are always evaluated completely.

| Hint | Meaning |
| --- | --- |
| `NotInMail` | The model returned a value which is not part of the email. It was dropped. |
| `NoFaxNumber` | A number was returned as fax number, but it is not labeled as such in the email. It was dropped. |
| `SenderDiffers` | The recognized address is not the sender, for example in a forwarded email. |
| `CountryDerived` | The email contains no country. It was derived from the prefix of the zip code (`D-`), the country code of the phone numbers or the domain of the email address, see below. |
| `OwnDomain` | The address belongs to your own organization. It was dropped, together with the other data of this person. |
| `MailTruncated` | The email was too long and has been cut. |

The country does not have to be written in the email. It is only proposed together with a zip code, and only if the evidence points to exactly one country and the form of the zip code fits to it. A generic domain such as `.com` or a phone number without country code says nothing. This works for Germany and its neighbors, Italy, Liechtenstein and Spain.

`UserTitle` contains salutation and academic title, for example `Frau Dr.`. The salutation is never derived from the first name. It is only proposed if the email contains clear evidence:

- a line such as `Anrede: Frau`
- the salutation in front of the full name, or in a greeting such as `Sehr geehrte Frau Vogt` in an older message
- pronouns next to the name, for example `(sie/ihr)` or `she/her`

If the evidence is contradictory, there is no salutation.

Language models sometimes repeat themselves endlessly within one field. The answer is then cut. If person and company are already complete, the answer is used. Otherwise, the model is asked again without this field, and the value is missing in the proposal. The log contains the name of the field, but not its content.

If the model does not return a usable answer after three attempts, `generation` only contains an error, for example `{"Version": 1, "Error": "AnswerTooLong"}`:

| Error | Meaning |
| --- | --- |
| `AnswerTooLong` | The answer exceeded the maximum length, mostly because of repetitions. |
| `InvalidAnswer` | The answer was not valid JSON. |
| `EmptyMail` | There was no text. |

If the model cannot be reached or rejects the request, the service answers with HTTP 500. The type of the error is logged: `docker compose logs rag | grep extract_customer_user`

## Limitations

- The checks prevent invented values, but not mix-ups: the phone number of another person in the same email passes them. Therefore an agent has to confirm the proposal.
- The prompt is written in German and tuned with German emails. Emails in other languages have not been measured.
- The flow proposes no customer ID and does not check whether the customer already exists. OTOBO does both.
- Attachments, images and logos are not read.
