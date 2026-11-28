#!/usr/bin/env python3
"""Per-ticket actions for Leantime: download files, add a comment, move status.

Token is read ONLY from env var `leantime_personal_access_token` and never printed.

  python leantime_actions.py files   --url <project-or-ticket URL> --ticket 12 [--dir .leantime/files]
  python leantime_actions.py comment --url <URL> --ticket 12 --text "..."
  python leantime_actions.py status  --url <URL> --ticket 12 --to in-progress|waiting-for-approval|<label name>
  python leantime_actions.py labels  --url <URL> --project 4
"""
import argparse, html, json, os, re, sys, urllib.request, urllib.error
from urllib.parse import urljoin, urlparse, urlencode
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leantime_tickets import Client, ENV_NAME, die, parse_url  # noqa: E402

ALIASES = {
    "in-progress": ["in progress", "inprogress", "doing", "working"],
    "waiting-for-approval": ["waiting for approval", "waiting approval", "awaiting approval", "in review", "review"],
}


def safe_name(name):
    return re.sub(r"[^\w.\- ]", "_", os.path.basename(name or "file")).strip() or "file"


def download(url, dest, token, base_host):
    req = urllib.request.Request(url)
    if urlparse(url).netloc == base_host:  # send token only to the Leantime host
        req.add_header("x-api-key", token)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read()
    except urllib.error.URLError as e:
        return {"url": url, "error": str(e)}
    if "text/html" in ctype:
        return {"url": url, "error": "got an HTML page (probably a login page), not the file"}
    with open(dest, "wb") as f:
        f.write(data)
    return {"url": url, "saved": dest, "bytes": len(data)}


def cmd_files(c, a, token, base):
    t = c.call("leantime.rpc.Tickets.Tickets.getTicket", {"id": a.ticket}) or {}
    out_dir = os.path.join(a.dir, f"ticket-{a.ticket}")
    os.makedirs(out_dir, exist_ok=True)
    host = urlparse(base).netloc
    results, seen = [], set()

    texts = [t.get("description") or ""]
    try:
        comments = c.call("leantime.rpc.Comments.Comments.getComments", {"module": "ticket", "entityId": a.ticket}) or []
        texts += [cm.get("text") or "" for cm in comments if isinstance(cm, dict)]
    except RuntimeError:
        pass
    # 1) images/links embedded in body and comments
    for txt in texts:
        for src in re.findall(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", txt):
            src = html.unescape(src)
            full = urljoin(base + "/", src)
            if full in seen or full.startswith("mailto:"):
                continue
            is_img = re.search(r"\.(png|jpe?g|gif|webp|svg|bmp)(\?|$)", full, re.I) or "/files/get" in full
            if not (is_img or urlparse(full).netloc == host and "/files/" in full):
                continue
            seen.add(full)
            name = safe_name(re.sub(r"\?.*", "", full.rsplit("/", 1)[-1]) or f"embedded-{len(seen)}")
            results.append(download(full, os.path.join(out_dir, f"{len(seen):02d}-{name}"), token, host))
    # 2) files attached to the ticket
    try:
        files = c.call("leantime.rpc.Files.Files.getFilesByModule", {"module": "ticket", "entityId": a.ticket}) or []
    except RuntimeError as e:
        files, _ = [], results.append({"error": f"getFilesByModule failed: {e}"})
    for f in files if isinstance(files, list) else []:
        q = urlencode({"module": f.get("module", "ticket"), "encName": f.get("encName"),
                       "ext": f.get("extension"), "realName": f.get("realName")})
        full = f"{base}/files/get?{q}"
        if full in seen:
            continue
        seen.add(full)
        name = safe_name(f.get("realName") or f"{f.get('encName')}.{f.get('extension')}")
        results.append(download(full, os.path.join(out_dir, name), token, host))

    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)
    ok = [r for r in results if "saved" in r]
    print(f"Downloaded {len(ok)}/{len(results)} file(s) for ticket #{a.ticket} into {out_dir}")
    for r in results:
        print(" -", r.get("saved") or f"FAILED {r.get('url', '')}: {r.get('error')}")


def cmd_comment(c, a, *_):
    a.text = a.text.strip()
    if "\n" in a.text or len(a.text) > 300:
        die("Comment must be a single short line (max 300 chars). Keep Leantime comments to one sentence.")
    params = {"values": {"text": a.text, "father": 0}, "module": "ticket", "entityId": a.ticket}
    try:
        r = c.call("leantime.rpc.Comments.Comments.addComment", params)
    except RuntimeError:
        r = c.call("leantime.rpc.Comments.Comments.addComments", params)
    print(f"Comment added to ticket #{a.ticket} (result: {r})")


def resolve_status(labels, wanted):
    w = wanted.strip().lower()
    names = ALIASES.get(w, [w.replace("-", " ")])
    for key, v in labels.items():
        n = str(v.get("name", "") if isinstance(v, dict) else v).strip().lower()
        if n in names or any(x in n for x in names):
            return key, n
    if w.lstrip("-").isdigit() and w in {str(k) for k in labels}:
        return w, w
    return None, None


def cmd_status(c, a, *_):
    t = c.call("leantime.rpc.Tickets.Tickets.getTicket", {"id": a.ticket}) or {}
    pid = int(t.get("projectId") or a.project or 0)
    labels = c.call("leantime.rpc.Tickets.Tickets.getStatusLabels", {"projectId": pid}) or {}
    key, name = resolve_status(labels, a.to)
    if key is None:
        die(f"No status matching '{a.to}'. Available: " +
            ", ".join(f"{k}={v.get('name') if isinstance(v, dict) else v}" for k, v in labels.items()))
    try:
        c.call("leantime.rpc.Tickets.Tickets.patch", {"id": a.ticket, "params": {"status": key}})
    except RuntimeError:
        c.call("leantime.rpc.Tickets.Tickets.updateTicket", {"values": {**t, "id": a.ticket, "status": key}})
    print(f"Ticket #{a.ticket} moved to '{name}' (status {key})")


def cmd_labels(c, a, *_):
    labels = c.call("leantime.rpc.Tickets.Tickets.getStatusLabels", {"projectId": a.project}) or {}
    for k, v in labels.items():
        print(f"{k}: {v.get('name') if isinstance(v, dict) else v} ({v.get('statusType') if isinstance(v, dict) else ''})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("files", "comment", "status", "labels"):
        p = sub.add_parser(name)
        p.add_argument("--url", required=True, help="Leantime project or ticket URL (host is taken from it)")
        p.add_argument("--ticket", type=int, required=name != "labels")
        p.add_argument("--project", type=int)
        if name == "files":
            p.add_argument("--dir", default=os.path.join(".leantime", "files"))
        if name == "comment":
            p.add_argument("--text", required=True)
        if name == "status":
            p.add_argument("--to", required=True)
    a = ap.parse_args()
    token = os.environ.get(ENV_NAME) or die(f"Env var '{ENV_NAME}' is not set (see SKILL.md).")
    base, pid, _ = parse_url(a.url)
    a.project = a.project or pid
    c = Client(base, token)
    {"files": cmd_files, "comment": cmd_comment, "status": cmd_status, "labels": cmd_labels}[a.cmd](c, a, token, base)


if __name__ == "__main__":
    main()
