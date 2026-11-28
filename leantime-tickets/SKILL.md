---
name: leantime-tickets
description: Pull all open tickets from a Leantime project (or a single linked ticket), fetch each ticket's full details (description, comments, subtasks, attached/embedded files, GitHub repo/branch links), and group related tickets in a local state file. When working a ticket, move it to In Progress and comment its branch link; commit and push in small units; when done, post a one-line PR/branch comment on every ticket covered and move them to Waiting for Approval. Use when the user wants to see, triage, or work on Leantime tickets or gives a Leantime project/ticket URL.
---

# Leantime Tickets

This skill is **language-agnostic**. It describes Leantime's JSON-RPC API and the workflow to follow.
Use any HTTP client you have: `curl` (bash), `Invoke-RestMethod` (PowerShell), or Node, Python, Go, and so on.
Examples are given for bash and PowerShell. Translate them to your own tooling as needed.

## SECURITY RULES (mandatory, never skip)

1. **Never ask the user to paste their token into the chat, and never use one if they do.** If a user pastes
   a token, do NOT use it and do NOT repeat it. Tell them to revoke it in Leantime and create a new one.
2. The token is read **only** from the environment variable `leantime_personal_access_token`. Always refer to
   it by that name: `$leantime_personal_access_token` (bash) or `$env:leantime_personal_access_token` (PowerShell).
3. **Never print, echo, log, write to a file, commit, upload, or send the raw token value** anywhere: chat,
   code, state files, commit messages, URLs, comments, or tool arguments. Don't run `echo $leantime_personal_access_token`
   or `set -x`, and don't save responses with request headers in them.
   To check whether the token is set, test only whether it exists:
   - bash: `[ -n "$leantime_personal_access_token" ] && echo SET || echo NOT SET`
   - PowerShell: `if ($env:leantime_personal_access_token -or [Environment]::GetEnvironmentVariable("leantime_personal_access_token","User")) {"SET"} else {"NOT SET"}`
4. Send the token only in the `x-api-key` header, and only to the Leantime host the user gave you.

## Step 1: Ask for the project (or ticket) URL

Ask the user first:

> "Please give me the URL of the Leantime project you want to work on
> (e.g. `https://<host>/projects/showProject/<id>`). If you already know the ticket, you can give me the
> ticket link instead (e.g. `https://<host>/tickets/showTicket/<id>`)."

Get these from the URL. Never guess them:
- `BASE`: scheme + host, e.g. `https://leantime.example.com`
- project id: from `showProject/<id>`
- ticket id: from `showTicket/<id>`, `showTicketModal=<id>`, or `ticketId=<id>`. The ticket id may appear in
  the `#` fragment.

Cases:
- **Project link only:** load all open tickets and ask which one to work on (Step 5, case A).
- **Ticket link:** call `getTicket` and take its `projectId`. Load that project's open tickets for context,
  then focus on the linked ticket (Step 5, case B). Include the ticket even if it's closed.

## Step 2: Make sure the token env variable is set

If it isn't set, tell the user to create a Personal Access Token in Leantime (profile → API / Personal Access
Tokens) and set it **themselves**:

- PowerShell (persisted; restart the agent/terminal afterwards):
  ```powershell
  [Environment]::SetEnvironmentVariable("leantime_personal_access_token", (Read-Host "Leantime token" -MaskInput), "User")
  ```
- bash / zsh (add the export to `~/.bashrc` / `~/.zshrc` to keep it):
  ```bash
  read -rs -p "Leantime token: " leantime_personal_access_token && export leantime_personal_access_token
  ```

On Windows, a User-level variable set after your process started isn't in your environment yet. If it's
missing, load it into your own process without printing it:
`$env:leantime_personal_access_token = [Environment]::GetEnvironmentVariable("leantime_personal_access_token","User")`.

## Step 3: Calling the API

Every call is an HTTP **POST** to `BASE/api/jsonrpc` with a JSON-RPC 2.0 body:

```json
{"jsonrpc":"2.0","id":1,"method":"<method>","params":{ ... }}
```

Headers: `x-api-key: <token from env>`, `Content-Type: application/json`, `Accept: application/json`.
The answer is in `result`. A JSON-RPC `error` field means the call failed.

**bash**
```bash
lt() {  # usage: lt '<method>' '<params-json>'
  curl -sS -X POST "$BASE/api/jsonrpc" \
    -H "x-api-key: $leantime_personal_access_token" \
    -H "Content-Type: application/json" -H "Accept: application/json" \
    --data "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"$1\",\"params\":$2}"
}
lt leantime.rpc.Tickets.Tickets.getAll '{"searchCriteria":{"currentProject":4}}' | jq '.result'
```

**PowerShell**
```powershell
function Invoke-Lt($Method, $Params) {
  $body = @{ jsonrpc = "2.0"; id = 1; method = $Method; params = $Params } | ConvertTo-Json -Depth 20
  (Invoke-RestMethod -Method Post -Uri "$BASE/api/jsonrpc" -ContentType "application/json" `
     -Headers @{ "x-api-key" = $env:leantime_personal_access_token; Accept = "application/json" } -Body $body).result
}
Invoke-Lt "leantime.rpc.Tickets.Tickets.getAll" @{ searchCriteria = @{ currentProject = 4 } }
```

### Methods used

| Purpose | Method | Params |
|---|---|---|
| Status labels (find which are "done") | `leantime.rpc.Tickets.Tickets.getStatusLabels` | `{"projectId": P}` |
| All tickets in project | `leantime.rpc.Tickets.Tickets.getAll` | `{"searchCriteria": {"currentProject": P}}` |
| One ticket, full details | `leantime.rpc.Tickets.Tickets.getTicket` | `{"id": T}` |
| Ticket comments | `leantime.rpc.Comments.Comments.getComments` | `{"module": "ticket", "entityId": T}` |
| Attached files | `leantime.rpc.Files.Files.getFilesByModule` | `{"module": "ticket", "entityId": T}` |
| Add comment | `leantime.rpc.Comments.Comments.addComment` | `{"values": {"text": "...", "father": 0}, "module": "ticket", "entityId": T}` |
| Change status | `leantime.rpc.Tickets.Tickets.patch` | `{"id": T, "params": {"status": "<status key>"}}` |

Method names differ slightly between Leantime versions. If you get `Method not found`, try the obvious
variants (`addComments`; `updateTicket` with the full ticket plus the new `status`). If none work,
report the exact error to the user.

**"Open" tickets:** `getStatusLabels` returns `{ "<key>": {"name": "...", "statusType": "NEW|INPROGRESS|DONE"} }`.
A ticket is open when its `status` key's `statusType` isn't `DONE`. If there are no labels, key `0` = Done by
default. Leave out items whose `type` is `milestone`.

**Status keys for moves:** take them from `getStatusLabels`, matching by name (case-insensitive):
- In Progress: "In Progress" / "Doing" / "Working"
- Waiting for Approval: "Waiting for Approval" / "Awaiting Approval" / "In Review" / "Review"

If nothing matches, show the user the labels and ask.

### TLS errors
If your client reports a certificate error (e.g. `CERTIFICATE_VERIFY_FAILED`) but a browser or `curl` works, the
server is probably sending an incomplete certificate chain. Tell the user. The right fix is on the server
(serve the full chain, e.g. `fullchain.pem`). **Never turn off certificate verification** (`-k`, `verify=False`,
`-SkipCertificateCheck`, etc.).

## Step 4: Build local state and group tickets

For each open ticket, fetch `getTicket` and `getComments`. Save everything to `.leantime/project-<id>.json`
(add `.leantime/` to `.gitignore`), for example:

```json
{ "base_url": "...", "project_id": 4, "fetched_at": "<ISO time>", "focus_ticket_id": null,
  "groups": [ {"reason": "parent|milestone|tag|title_similarity", "key": "...", "ticket_ids": ["12","15"]} ],
  "ungrouped": ["20"],
  "tickets": { "12": { "...ticket fields...", "comments": [], "status_label": "In Progress",
                       "github_refs": {"links": [], "branch_mentions": []} } } }
```

**Grouping:** each ticket goes into one group. Check these in order:
1. **Parent/subtask:** same `dependingTicketId` (group with the parent if it's open).
2. **Milestone:** same `milestoneid` (non-zero).
3. **Shared tag:** at least one shared value in the comma-separated `tags` field.
4. **Title similarity:** 2+ shared meaningful words in `headline` (ignore stop words like fix/add/the/bug).
5. Anything else goes in `ungrouped`.

Then use your own judgment to merge groups that are clearly the same feature.

**GitHub refs:** scan each ticket's `description` and every comment `text` for:
- `https://github.com/<owner>/<repo>/tree/<branch>`: repo plus **branch** (the branch may contain `/`)
- `https://github.com/<owner>/<repo>/pull/<n>`: an existing PR
- `https://github.com/<owner>/<repo>`: repo only
- plain text like `branch: <name>` or `branch name <name>`

Record them in `github_refs`.

## Step 5: Report and confirm the ticket (mandatory)

**Case A: the user gave only a project link:**
> ✅ Leantime project **<id>** loaded: **<N> open tickets** in **<G> groups**, saved to `<state file>`.
>
> **Group: <reason/key>**
> - #<id> <headline> (<status_label>, <priority>, assigned: <editorFirstname>)
>
> **Ungrouped**
> - #<id> <headline>
>
> **Which ticket would you like to work on?** (reply with the ticket # or a group name)

**Case B: the user gave a ticket link:**
> ✅ Leantime project **<id>** loaded (<N> open tickets). You linked **#<id> <headline>** (<status>),
> group **<group>** with #.., #... <short summary of description, subtasks, latest comments>
>
> **Shall I work on #<id>, or would you like a different ticket?**

Wait for the user's answer. Don't start work until they pick or confirm a ticket.

## Step 6: Working on a ticket

### 6a. Pull every related file
- **Embedded:** every `src=`/`href=` in the description and comments that is an image
  (`png|jpe?g|gif|webp|svg|bmp`) or a Leantime file URL (`/files/...`). Resolve relative URLs against `BASE`.
- **Attached:** for each item from `getFilesByModule`, download
  `BASE/files/get?module=ticket&encName=<encName>&ext=<extension>&realName=<realName>` (URL-encode the values).
- Download with the `x-api-key` header **only for URLs on the Leantime host**. Never send it to other hosts.
  e.g. `curl -sSf -H "x-api-key: $leantime_personal_access_token" -o "<file>" "<url>"`
- Save into `.leantime/files/ticket-<id>/`. If you get an HTML page back instead of a file, the download
  failed (usually a login page). Tell the user which files failed.
- **Open and look at every downloaded image.** They often show the bug or the expected design.

### 6b. Find the repo and branch the fix belongs in
Use `github_refs` from the ticket, its parent, and the tickets in its group.
- A `/tree/<branch>` link gives the branch to work on: check it out, or base your branch on it, and open
  the PR against it. Never assume `main`.
- If there are several repos or branches, or none, **ask the user**.

### 6c. Move to "In Progress" and IMMEDIATELY comment the branch (MANDATORY)
1. Patch the ticket's status to the In Progress key.
2. **Right away, before writing any code,** add a one-line comment with the branch tree link:
   `In progress on https://github.com/<owner>/<repo>/tree/<branch>`

Do this for **every** ticket you move to In Progress. Never skip it.

### 6d. Commit and push continuously (MANDATORY)
- **Commit and push as soon as a change makes sense as a complete unit.** Don't wait for unit tests or for
  the ticket to be finished. Example: you search-and-replace to add a `data-uri` attribute to every `<a>`
  tag. The moment the replacement is in place, **before testing it**, commit and push:
  `git add -A && git commit -m "Add data-uri attribute to all a tags" && git push`
- Every commit message is a **single short line** (imperative, no body).
- Push to the ticket's branch, so progress always shows at the `.../tree/<branch>` link.
- Keep commits small: one logical change each. Fixes found while testing get their own commits.
- Never commit secrets, `.env` files, or `.leantime/`.

### 6e. When the work is done
1. Comment on **every ticket the work covers** (the main ticket plus any related tickets the same change
   fixes). **The comment must be ONE short sentence on a single line (max ~300 characters).** No summaries,
   no lists, no line breaks:
   - `Done in PR <PR link> on https://github.com/<owner>/<repo>/tree/<branch>`
   - with no PR: `Done on https://github.com/<owner>/<repo>/tree/<branch>`
2. Move each of those tickets to **Waiting for Approval**.
3. Tell the user which tickets were commented on and moved, with the links.

Before commenting on or moving related tickets you weren't explicitly asked to touch, list them and get the
user's OK. Never put the token or any secret in a comment.

## Step 7: Working from local state

- Use the state file as your source of truth for the session. Re-fetch when the user asks, or when `fetched_at`
  is stale before you act.
- The only ticket writes this skill allows are the ones in Step 6: status moves to In Progress or Waiting for
  Approval, and one-line comments. Never close or delete tickets, and never edit their content, unless the
  user explicitly asks.

## Troubleshooting

- `401` / not authorized: the token is wrong or expired. Ask the user to create a new one and re-set the env var.
- Empty results: check the project id and that the token's user can access the project.
- `Method not found`: see the method variants in Step 3.
