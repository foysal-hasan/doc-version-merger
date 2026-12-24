# API of Document version merger

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Document version merger

| Route | What it does |
|---|---|
| `POST /api/v1/doc-version-merger/merges` | Merging runs in the background. Read the merge until its status is no longer `merging`. |
| `GET /api/v1/doc-version-merger/merges` | The newest merges of the organization first. |
| `POST /api/v1/doc-version-merger/merges/example` | Three versions of an invented handbook, to try the product with. |
| `GET /api/v1/doc-version-merger/merges/{merge_id}` | The state of one merge, and how many passages still need a decision. |
| `DELETE /api/v1/doc-version-merger/merges/{merge_id}` | Deletes the merge, its decisions and its history for everyone. |
| `GET /api/v1/doc-version-merger/merges/{merge_id}/passages` | In the order of the document. |
| `PUT /api/v1/doc-version-merger/merges/{merge_id}/passages/{idx}/decision` | Chooses the text of one passage and records who chose it. It can change until the merge is final. |
| `POST /api/v1/doc-version-merger/merges/{merge_id}/passages/{idx}/explain` | Sends this passage to the AI provider. |
| `GET /api/v1/doc-version-merger/merges/{merge_id}/passages/{idx}` | One passage, for example to read an explanation once it is ready. |
| `POST /api/v1/doc-version-merger/merges/{merge_id}/finalize` | Decisions cannot change afterwards. |
| `GET /api/v1/doc-version-merger/merges/{merge_id}/history` | Who created, decided and finalized, newest first. |
| `GET /api/v1/doc-version-merger/merges/{merge_id}/export` | The merged document, once every passage is decided. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
