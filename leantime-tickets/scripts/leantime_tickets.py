#!/usr/bin/env python3
"""Fetch open Leantime tickets for a project, enrich with details, group related ones.

Token is read ONLY from env var `leantime_personal_access_token` and never printed.
"""
import argparse, json, os, re, sys, urllib.request, urllib.error
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

ENV_NAME = "leantime_personal_access_token"
STOPWORDS = set("a an the and or of to for in on with is are be fix add update new create bug issue task page from by at as it this that".split())


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


class Client:
    def __init__(self, base, token):
        self.endpoint = base.rstrip("/") + "/api/jsonrpc"
        self._token = token
        self._id = 0

    def call(self, method, params=None):
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "method": method, "id": self._id, "params": params or {}}).encode()
        req = urllib.request.Request(self.endpoint, data=body, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json", "x-api-key": self._token})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            die(f"HTTP {e.code} calling {method}: {e.read().decode(errors='replace')[:300]}")
        except urllib.error.URLError as e:
            die(f"Cannot reach Leantime: {e.reason}")
        if "error" in data:
            raise RuntimeError(f"{method}: {data['error']}")
        return data.get("result")


def parse_url(url):
    """Return (base, project_id or None, ticket_id or None)."""
    u = urlparse(url)
    if not (u.scheme and u.netloc):
        die("URL must start with https://<host>/")
    base = f"{u.scheme}://{u.netloc}"
    full = u.path + "?" + u.query + "#" + u.fragment
    p = re.search(r"showProject/(\d+)", full)
    t = (re.search(r"showTicket/(\d+)", full) or re.search(r"[?&#]showTicket[Modal]*=(\d+)", full)
         or re.search(r"[?&]ticketId=(\d+)", full))
    if not (p or t):
        die("URL must be a project link (/projects/showProject/<id>) or a ticket link (/tickets/showTicket/<id>)")
    return base, int(p.group(1)) if p else None, int(t.group(1)) if t else None


def done_status_keys(client, project_id):
    try:
        labels = client.call("leantime.rpc.Tickets.Tickets.getStatusLabels", {"projectId": project_id}) or {}
    except RuntimeError:
        labels = {}
    done = {str(k) for k, v in labels.items() if isinstance(v, dict) and str(v.get("statusType", "")).upper() == "DONE"}
    return done or {"0"}, labels  # Leantime default: 0 = Done


GH_RE = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/(tree|pull|commit|blob|issues)/([^\s\"'<>)]+))?(?=[\s\"'<>)]|$)")
BRANCH_RE = re.compile(r"\bbranch(?:\s*name)?\s*[:=]?\s*[`'\"]?([\w./-]+)[`'\"]?", re.I)


def find_github_refs(*texts):
    """Extract GitHub repo/branch/PR references from ticket body and comments."""
    refs, branches = [], set()
    for txt in texts:
        txt = str(txt or "")
        for m in GH_RE.finditer(txt):
            owner, repo, kind, rest = m.groups()
            ref = {"url": m.group(0), "repo": f"{owner}/{repo}"}
            if kind == "tree" and rest:
                ref["branch"] = rest.rstrip("/.,")
            elif kind == "pull" and rest:
                ref["pr"] = rest.split("/")[0]
            if ref not in refs:
                refs.append(ref)
        for m in BRANCH_RE.finditer(re.sub(r"<[^>]+>", " ", txt)):
            if m.group(1).lower() not in {"is", "the", "a", "to", "for", "name"}:
                branches.add(m.group(1).rstrip("/.,"))
    return {"links": refs, "branch_mentions": sorted(branches)}


def keywords(title):
    return {w for w in re.findall(r"[a-z0-9]+", (title or "").lower()) if len(w) > 2 and w not in STOPWORDS}


def tags(t):
    return {x.strip().lower() for x in str(t.get("tags") or "").split(",") if x.strip()}


def group_tickets(tickets):
    groups, assigned = [], set()
    by_id = {str(t["id"]): t for t in tickets}

    def add(kind, key, ids):
        ids = [i for i in ids if i not in assigned]
        if len(ids) >= 2 or (kind == "parent" and ids):
            assigned.update(ids)
            groups.append({"reason": kind, "key": key, "ticket_ids": ids,
                           "titles": [by_id[i].get("headline") for i in ids]})

    buckets = defaultdict(list)
    for t in tickets:
        p = str(t.get("dependingTicketId") or "")
        if p and p != "0":
            buckets[p].append(str(t["id"]))
    for p, kids in buckets.items():
        add("parent", p, ([p] if p in by_id else []) + kids)

    buckets = defaultdict(list)
    for t in tickets:
        m = str(t.get("milestoneid") or "")
        if m and m != "0":
            buckets[m].append(str(t["id"]))
    for m, ids in buckets.items():
        add("milestone", m, ids)

    buckets = defaultdict(list)
    for t in tickets:
        for tg in tags(t):
            buckets[tg].append(str(t["id"]))
    for tg, ids in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        add("tag", tg, ids)

    rest = [t for t in tickets if str(t["id"]) not in assigned]
    for i, t in enumerate(rest):
        tid = str(t["id"])
        if tid in assigned:
            continue
        kw = keywords(t.get("headline"))
        cluster = [tid] + [str(o["id"]) for o in rest[i + 1:]
                           if str(o["id"]) not in assigned and len(kw & keywords(o.get("headline"))) >= 2]
        add("title_similarity", ", ".join(sorted(kw))[:80], cluster)

    ungrouped = [str(t["id"]) for t in tickets if str(t["id"]) not in assigned]
    return groups, ungrouped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="Leantime project URL")
    ap.add_argument("--out", help="State file path (default .leantime/project-<id>.json)")
    ap.add_argument("--include-done", action="store_true")
    ap.add_argument("--no-details", action="store_true")
    a = ap.parse_args()

    token = os.environ.get(ENV_NAME)
    if not token:
        die(f"Env var '{ENV_NAME}' is not set. Ask the user to set it in their own terminal (see SKILL.md).")

    base, pid, focus_id = parse_url(a.url)
    c = Client(base, token)
    if focus_id is not None and pid is None:
        ft = c.call("leantime.rpc.Tickets.Tickets.getTicket", {"id": focus_id})
        if not isinstance(ft, dict) or not ft.get("projectId"):
            die(f"Ticket #{focus_id} not found or not accessible with this token.")
        pid = int(ft["projectId"])
    done, labels = done_status_keys(c, pid)

    all_t = c.call("leantime.rpc.Tickets.Tickets.getAll", {"searchCriteria": {"currentProject": pid}}) or []
    all_t = [t for t in all_t if str(t.get("projectId", pid)) == str(pid) and t.get("type", "task") != "milestone"]
    tickets = all_t if a.include_done else [t for t in all_t if str(t.get("status")) not in done]
    if focus_id is not None and str(focus_id) not in {str(t["id"]) for t in tickets}:
        tickets.append({"id": focus_id, "projectId": pid})  # include even if closed; details filled below

    if not a.no_details:
        for t in tickets:
            try:
                d = c.call("leantime.rpc.Tickets.Tickets.getTicket", {"id": int(t["id"])})
                if isinstance(d, dict):
                    t.update(d)
            except RuntimeError as e:
                t["_detail_error"] = str(e)
            try:
                t["comments"] = c.call("leantime.rpc.Comments.Comments.getComments",
                                       {"module": "ticket", "entityId": int(t["id"])}) or []
            except RuntimeError as e:
                t["comments"], t["_comments_error"] = [], str(e)
            t["github_refs"] = find_github_refs(
                t.get("description"), *[cm.get("text") for cm in t["comments"] if isinstance(cm, dict)])
            sl = labels.get(str(t.get("status")))
            t["status_label"] = sl.get("name") if isinstance(sl, dict) else None

    groups, ungrouped = group_tickets(tickets)
    out = a.out or os.path.join(".leantime", f"project-{pid}.json")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    state = {"base_url": base, "project_id": pid,
             "fetched_at": datetime.now(timezone.utc).isoformat(),
             "open_only": not a.include_done,
             "focus_ticket_id": str(focus_id) if focus_id is not None else None,
             "ticket_count": len(tickets),
             "groups": groups, "ungrouped": ungrouped, "refined_by_agent": False,
             "tickets": {str(t["id"]): t for t in tickets}}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False, default=str)

    print(f"Saved {len(tickets)} ticket(s) for project {pid} to {out}")
    if focus_id is not None:
        ft = state["tickets"].get(str(focus_id), {})
        print(f"FOCUS TICKET: #{focus_id} {ft.get('headline')} (status: {ft.get('status_label')})")
    for g in groups:
        print(f"- [{g['reason']}: {g['key']}] " + "; ".join(f"#{i} {t}" for i, t in zip(g["ticket_ids"], g["titles"])))
    if ungrouped:
        print("- [ungrouped] " + ", ".join(f"#{i}" for i in ungrouped))


if __name__ == "__main__":
    main()
