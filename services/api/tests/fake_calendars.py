"""Google Calendar and Microsoft calendars in memory, with made-up events. They keep their state between calls, so a reply can be lost after the work was done."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx

ME = "rowan@consultant.example"
NOON = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


class Calendars:
    """A provider with calendars. Google and Microsoft addresses are both answered from the same store."""

    def __init__(self):
        self.store, self.log, self.fault = {}, [], {}
        self.changes, self.expired, self.page = [], False, 100
        self.lose, self.refuse, self.writes = 0, 0, []  # How many of the next writes happen without a reply, or are refused.

    def put(self, cal, id_, days=1, **kw):
        start = kw.get("start") or NOON + timedelta(days=days)
        event = {"id": id_, "title": id_, "start": start, "end": start + timedelta(hours=1), "gone": False, "raw": {}, **kw}
        self.store.setdefault(cal, {})[id_] = event
        self.touch(cal, event)
        return event

    def touch(self, cal, event):
        self.changes.append((cal, event["id"]))
        event["v"] = len(self.changes)

    def remove(self, cal, id_, forget=False):
        self.store[cal][id_]["gone"] = True
        if forget:
            del self.store[cal][id_]
        else:
            self.changes.append((cal, id_))

    def google(self, e):
        if e["gone"]:
            return {"id": e["id"], "status": "cancelled"}
        return {"id": e["id"], "summary": e["title"], "etag": f'"{e["v"]}"', "iCalUID": f"{e['id']}@uid", "start": {"dateTime": iso(e["start"])}, "end": {"dateTime": iso(e["end"])}, **e["raw"]}

    def microsoft(self, e):
        at = lambda t: {"dateTime": t.strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}  # noqa: E731
        return {"id": e["id"], "subject": e["title"], "changeKey": str(e["v"]), "iCalUId": f"{e['id']}@uid", "start": at(e["start"]), "end": at(e["end"]), "isAllDay": False, "isCancelled": e["gone"],
                "showAs": "busy", "sensitivity": "normal", "body": {"contentType": "text", "content": "notes"}, "responseStatus": {"response": "organizer"}, **e["raw"]}  # fmt: skip

    def __call__(self, r):
        path, q = unquote(r.url.raw_path.decode().split("?")[0]), r.url.params
        self.log.append((r.method, r.url.host, path, dict(q), dict(r.headers)))
        ok = lambda body, code=200: httpx.Response(code, json=body)  # noqa: E731
        mine = "graph" in r.url.host
        parts = path.split("/calendars/", 1)[1].split("/")
        cal, rest = parts[0], parts[1:]
        if cal == "primary":
            cal = ME
        if code := self.fault.get(cal):
            return ok({}, code)
        events = self.store.get(cal, {})
        shape = self.microsoft if mine else self.google
        if r.method != "GET":
            return self.write(r, cal, rest[1] if len(rest) == 2 else None, mine, shape)
        if q.get("$filter"):
            return ok({"value": [shape(e) for e in events.values() if not e["gone"] and any(p["value"] in q["$filter"] for p in e["raw"].get("singleValueExtendedProperties", []))]})
        if len(rest) == 2:
            if code := self.fault.get(rest[1]):
                return ok({}, code)
            e = events.get(rest[1])
            return ok(shape(e)) if e and not (mine and e["gone"]) else ok({}, 404)
        if q.get("syncToken"):
            if self.expired:
                return ok({}, 410)
            ids = dict.fromkeys(i for c, i in self.changes[int(q["syncToken"]) :] if c == cal)
            return ok({"items": [shape(events[i]) for i in ids if i in events], "nextSyncToken": str(len(self.changes))})
        a, b = (datetime.fromisoformat(q[k]) for k in (("startDateTime", "endDateTime") if mine else ("timeMin", "timeMax")))
        rows = [shape(e) for e in events.values() if not e["gone"] and e["end"] > a and e["start"] < b]
        n = int(q.get("$skip") or q.get("pageToken") or 0)
        more = n + self.page < len(rows)
        if mine:
            link = str(r.url.copy_merge_params({"$skip": str(n + self.page)}))
            return ok({"value": rows[n : n + self.page], **({"@odata.nextLink": link} if more else {})})
        return ok({"items": rows[n : n + self.page], "timeZone": "Europe/London", **({"nextPageToken": str(n + self.page)} if more else {"nextSyncToken": str(len(self.changes))})})

    def write(self, r, cal, id_, mine, shape):
        """Does what is asked, like the provider would, and then perhaps loses the reply."""
        body = json.loads(r.content) if r.content else {}
        self.writes.append((r.method, cal, id_, body, dict(r.url.params)))
        if self.refuse:
            self.refuse -= 1
            return httpx.Response(429, json={}, headers={"retry-after": "1"})
        events = self.store.setdefault(cal, {})
        e = events.get(id_)
        if r.method == "POST":
            same = next((x for x in events.values() if mine and x["raw"].get("transactionId") == body["transactionId"]), None)
            if not mine and body["id"] in events:
                return httpx.Response(409, json={})
            if same is None:
                self.serial = getattr(self, "serial", 0) + 1
                same = self.put(cal, f"new{self.serial}" if mine else body["id"])
                self.apply(same, body, mine)
            e = same
        elif e is None or e["gone"]:
            return httpx.Response(404 if mine else 410, json={})
        elif not mine and r.headers["if-match"] != shape(e)["etag"]:
            return httpx.Response(412, json={})
        elif r.method == "PATCH":
            self.apply(e, body, mine)
            self.touch(cal, e)
        else:
            self.remove(cal, id_)
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout("lost")
        return httpx.Response(204) if r.method == "DELETE" else httpx.Response(200, json=shape(e))

    def apply(self, e, body, mine):
        body = {k: v for k, v in body.items() if k != "id"}
        e["title"] = body.pop("subject" if mine else "summary", e["title"])
        if "start" in body and "date" not in {k for k, v in body["start"].items() if v} and not body.get("isAllDay"):
            for k in ("start", "end"):
                e[k] = datetime.fromisoformat(body.pop(k)["dateTime"]).replace(tzinfo=UTC)
                e["raw"].pop(k, None)
        e["raw"] |= {k: {a: b for a, b in v.items() if b is not None} if isinstance(v, dict) else v for k, v in body.items()}


def approve_rules(db, sync, owner_id):
    """What approving in the app does, for tests that are about something else. Returns the authority to write copies."""
    from stratum import models as m
    from stratum.crypto import canonical_hash
    from stratum.integrations import calendar_sync

    approval = m.Approval(action="calendar.sync", target_id=str(sync.id), payload_hash=canonical_hash(calendar_sync.terms(db, sync, sync.rules)), status="used", expires_at=m.now(), requested_by=owner_id)
    db.add(approval)
    db.flush()
    policy = m.CalendarSyncPolicy(sync_id=sync.id, number=1, rules=sync.rules, approval_id=approval.id, expires_at=m.now() + timedelta(days=365))
    db.add(policy)
    db.flush()
    sync.policy_id, sync.state = policy.id, "active"
    return {"policy_id": str(policy.id)}
