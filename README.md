# Document version merger

Join two edited copies of a document, decide the conflicts and keep a record of who approved what.

![A conflict between two versions of a fee, and a passage that may be out of date](docs/images/main.png)

## What it does

For two people who edited copies of the same document. Add the original and both copies, and get one document:

- **What only one person changed** is merged and listed, so that you can check it or undo it.
- **What both changed in different words** is combined, and waits for somebody to approve it.
- **What both changed in the same words** is a conflict. Choose one version, the original or both, or write your own.
- **What may be out of date**: when one version changes "14 days" to "21 days", other passages that still say
  "14 days" about the same thing are pointed out.
- **Changed numbers, dates and words such as "may" and "must"** are named above each passage.
- **A history** says who decided what, in which passage, and when. Finalizing closes the document.

The merged document downloads as Markdown text once every passage is decided.

## How it works

```
original ─┐
version A ─┼─► paragraphs, headings, ─► paired by ─► word by word ─► merged by one side │ to approve │ conflict
version B ─┘   list items, table rows   similarity   comparison                         ▼
                                                               decisions ──► finalize ──► download
```

1. Each text is cut into paragraphs, headings, list items, table rows and code blocks.
2. A paragraph is paired with its counterpart when at least half of its words are the same.
3. If both versions changed a paragraph, their edits are combined only when unchanged words lie between them. Code and
   the settings at the top of a Markdown file are never combined.
4. Text with one paragraph per line and no blank lines, as Word saves it, is compared line by line.

The comparison runs in a separate process with limits on time and memory.

## Where AI is used, and how it is checked

Merging uses no AI. It is a comparison of text, and the same input always gives the same result.

For a changed passage you can ask Claude to explain what each version changes in meaning. You can also ask for this
when you start a merge; then the first 20 conflicts are explained. Code checks the answer:

- Quotes must stand in the version they name, or they are removed.
- Numbers that no version contains are named as a problem. Suggested wording with such a number is hidden.
- If the versions contradict each other, suggested wording is hidden, because a person has to decide.

An explanation never decides anything. If the AI is switched off or fails, the passage says why and you decide without
it. The checks were tested with prepared answers. Output of the live model has not been tried.

## Try it with the API

Create a key on the account page, then add three texts:

```sh
curl http://127.0.0.1:8000/api/v1/doc-version-merger/merges \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"title": "Fees", "name_a": "Ana", "name_b": "Bo",
       "base": "The fee is $30.\n\nSchools pay nothing.",
       "a": "The fee is $40.\n\nSchools pay nothing.",
       "b": "The fee is $35.\n\nSchools and clubs pay nothing."}'
```

```json
{"id": "01a2a69b-1204-7c7f-8637-d54c8afe036c", "title": "Fees", "status": "merging", "pending": 0, …}
```

Ask what needs a decision, and decide:

```sh
curl "http://127.0.0.1:8000/api/v1/doc-version-merger/merges/$ID/passages?view=pending" -H "Authorization: Bearer $KEY"
```

```json
[{"idx": 0, "status": "conflict", "base": "The fee is $30.", "a": "The fee is $40.", "b": "The fee is $35.",
  "reason": "Both versions changed the same words, or words next to each other.",
  "facts": ["A changes $30 to $40", "B changes $30 to $35"], "revision": 0, …}]
```

```sh
curl -X PUT http://127.0.0.1:8000/api/v1/doc-version-merger/merges/$ID/passages/0/decision \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"choice": "a", "revision": 0}'
curl http://127.0.0.1:8000/api/v1/doc-version-merger/merges/$ID/export -H "Authorization: Bearer $KEY"
```

```
The fee is $40.

Schools and clubs pay nothing.
```

## Limits

- **Markdown and plain text only**, as UTF-8. Save Word files and PDFs as text first. Their formatting, comments and
  tracked changes are lost.
- Each text may have up to 1,000,000 characters and 3,000 paragraphs, list items and table rows. All three together
  must stay under 5 MB.
- A paragraph that one person **moved** counts as removed and added. If the other person edited it, you get a conflict
  about the old place, and the new place holds the text without that edit.
- A paragraph that was rewritten so that less than half of its words are left counts as removed and added too.
- A change by one person needs no approval, even when it changes the meaning. Look at "All changes" before you
  finalize.
- Combining and the warnings about old values look at words, not at meaning. Edits in different sentences can still
  contradict each other.
- Words are found by the spaces between them. In Chinese, Japanese or Thai a whole clause counts as one word, so more
  passages become conflicts. Obligation words, units and month names are recognised in English only.
- Without the original, most differences become conflicts.
- Spaces at the end of a line and repeated blank lines are not kept, except the two spaces that mean a line break in
  Markdown.

## Data and privacy

- **Stored**: the passages of all three versions, the decisions, and a history with the email address of each person.
  The three complete texts are deleted as soon as they are compared.
- **Who sees it**: everyone in the organization, and its API keys. All of them can decide and finalize.
- **How long**: until somebody deletes the merge. Nothing is deleted by age.
- **Sent to Anthropic**: only passages that somebody asks about, or conflicts if you tick the box when you start.
- **Deleting a merge** removes the passages, the decisions and the history, at once and for everyone. Download what
  you need as a record first. Database backups keep it until they expire, after 14 days in the standard setup.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/doc_version_merger/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
