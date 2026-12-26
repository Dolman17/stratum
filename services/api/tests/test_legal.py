"""Legal sources, freshness and research (gate A12). Page replies are replayed; live sites are checked separately."""

import socket
import uuid
from datetime import timedelta

import httpx
import pytest
from stratum import models as m
from stratum.services import legal

XML = """<Legislation xmlns="http://www.legislation.gov.uk/namespaces/legislation" xmlns:dc="http://purl.org/dc/elements/1.1/" RestrictStartDate="2026-10-30">
<Metadata xmlns="http://www.legislation.gov.uk/namespaces/metadata"><dc:title>Synthetic Rights Act</dc:title></Metadata>
<Body><P1group RestrictStartDate="{start}"><Title>Right to be heard</Title><P1 id="section-10"><Pnumber>10</Pnumber><P1para><Text>{text}</Text></P1para></P1></P1group></Body></Legislation>"""


@pytest.fixture
def site(replay, monkeypatch):
    state = {"text": "A worker may be accompanied at a hearing.", "start": "2020-01-01", "status": 200, "robots": "User-agent: *\nAllow: /", "seen": []}
    monkeypatch.setattr(legal, "PAUSE", 0)
    monkeypatch.setattr(legal, "check_address", lambda host: None)
    legal._robots.clear()

    def reply(r):
        state["seen"].append(str(r.url))
        if r.url.path == "/robots.txt":
            return httpx.Response(200, text=state["robots"])
        return httpx.Response(state["status"], text=XML.format(**{k: state[k] for k in ("text", "start")}), headers={"content-type": "application/xml"})

    replay(reply)
    return state


@pytest.fixture
def act(owner, site, work):
    row = owner.post("/legal-sources", {"url": "https://www.legislation.gov.uk/ukpga/1999/26/section/10", "title": "Synthetic Rights Act", "publisher": "legislation.gov.uk", "authority_type": "legislation", "jurisdictions": ["england_wales"]})
    work()
    return row["id"]


def ask(owner, question="hearing accompanied", where="england_wales", on="2026-05-01", **kw):
    r = owner.post("/research", {"question": question, "jurisdiction": where, "as_at": on, **kw})
    return owner.post(f"/research/{r['id']}/search")


def test_result_shows_authority_dates_and_verification(owner, act):
    out = ask(owner)["results"]
    item = out["items"][0]
    assert item["authority_type"] == "legislation" and "accompanied" in item["text"] and item["retrieved_at"] and item["url"].startswith("https://www.legislation.gov.uk")
    assert any("Not yet verified" in f for f in item["flags"])
    owner.post(f"/legal-versions/{item['legal_version_id']}/verify")
    assert not any("Not yet verified" in f for f in ask(owner)["results"]["items"][0]["flags"])


def test_wrong_jurisdiction_is_left_out_with_a_reason(owner, act):
    out = ask(owner, where="northern_ireland")["results"]
    assert out["items"] == [] and out["left_out"][0]["title"] == "Synthetic Rights Act" and out["warnings"]


def test_change_keeps_history_and_alerts(owner, act, site, work):
    site["text"], site["start"] = "A worker may be accompanied by a chosen companion.", "2026-07-01"
    owner.post(f"/legal-sources/{act}/refresh")
    work()
    versions = owner.get(f"/legal-sources/{act}/versions")
    assert [v["number"] for v in versions] == [2, 1]
    change = owner.get("/legal-changes")[0]
    assert change["status"] == "pending"
    before = ask(owner, on="2026-05-01")["results"]["items"][0]
    after = ask(owner, on="2026-08-01")["results"]["items"][0]
    assert "at a hearing" in before["text"] and "chosen companion" in after["text"]
    owner.post(f"/legal-changes/{change['id']}/review", {"status": "reviewed", "note": "Templates checked"}, version=change["version"])
    assert owner.get("/legal-changes") == []


def test_unavailable_and_stale_sources_are_flagged(owner, act, site, work, db):
    site["status"] = 503
    owner.post(f"/legal-sources/{act}/refresh")
    for _ in range(3):
        work(due=True)
    item = ask(owner)["results"]["items"][0]
    assert any("could not be reached" in f for f in item["flags"])
    db.query(m.LegalSource).update({"last_checked_at": m.now() - timedelta(days=400), "status": "current"})
    db.commit()
    assert any("out of date" in f for f in ask(owner)["results"]["items"][0]["flags"])


def test_robots_refusal_is_respected(owner, site, work):
    site["robots"] = "User-agent: *\nDisallow: /"
    owner.post("/legal-sources", {"url": "https://www.legislation.gov.uk/ukpga/1999/26", "title": "A", "publisher": "p", "authority_type": "legislation", "jurisdictions": ["england_wales"]})
    work(due=True)
    assert all(u.endswith("robots.txt") for u in site["seen"])


@pytest.mark.parametrize("url", ["http://www.legislation.gov.uk/x", "https://evil.example/x", "https://www.legislation.gov.uk@evil.example/", "https://127.0.0.1/", "file:///etc/passwd", "https://www.legislation.gov.uk:8443/"])
def test_only_official_https_hosts(owner, url):
    owner.post("/legal-sources", {"url": url, "title": "x", "publisher": "p", "authority_type": "guidance", "jurisdictions": ["england_wales"]}, expect=422)


def test_private_addresses_are_not_contacted(monkeypatch):
    for ip in ("127.0.0.1", "10.0.0.8", "169.254.169.254", "::1"):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, ip=ip, **k: [(0, 0, 0, "", (ip, 443))])
        with pytest.raises(legal.Unavailable):
            legal.check_address("www.gov.uk")


def test_research_never_sends_the_question_out(owner, act, site):
    n = len(site["seen"])
    ask(owner, question="Can Mara Quill be accompanied?")
    assert len(site["seen"]) == n


def test_policy_version_in_force_and_manual_guidance(owner, world, work):
    p = owner.post("/policies", {"client_id": world.a["id"], "title": "Disciplinary policy"})
    v = owner.upload("p.txt", b"Policy text", client_id=world.a["id"], kind="policy")["version"]
    work()
    owner.post("/policy-versions", {"policy_id": p["id"], "source_version_id": v["id"], "effective_from": "2026-01-01"})
    out = ask(owner, client_id=world.a["id"])["results"]
    assert out["policies"][0]["title"] == "Disciplinary policy"
    assert ask(owner, client_id=world.a["id"], on="2025-01-01")["results"]["policies"] == []
    assert uuid.UUID(p["id"])


def test_advice_cites_real_sources_only(owner, act, world, work):
    v = owner.upload("s.txt", b"The contract gives four weeks notice.", client_id=world.a["id"], matter_id=world.case_a["id"])["version"]
    work()
    a = owner.post("/advice", {"matter_id": world.case_a["id"], "question": "Notice?", "draft": "Four weeks applies."})
    a = owner.post(f"/advice/{a['id']}/approve", {"acknowledge_unsupported": False}, version=a["version"], expect=409)
    row = owner.get("/advice")["items"][0]
    bad = [{"source_version_id": v["id"], "quote": "gives twelve weeks notice"}]
    owner.patch(f"/advice/{row['id']}", {"citations": bad}, row["version"], expect=422)
    row = owner.patch(f"/advice/{row['id']}", {"citations": [{"source_version_id": v["id"], "quote": "gives four weeks notice"}]}, row["version"])
    done = owner.post(f"/advice/{row['id']}/approve", {}, version=row["version"])
    assert done["status"] == "approved"


REAL_SHAPE = b"""<Legislation xmlns="http://www.legislation.gov.uk/namespaces/legislation" xmlns:u="http://www.legislation.gov.uk/namespaces/metadata"
 xmlns:dc="http://purl.org/dc/elements/1.1/" RestrictStartDate="2026-10-30"><u:Metadata><dc:title>Synthetic Act 2020</dc:title><u:UnappliedEffects>
<u:UnappliedEffect RequiresApplied="true"><u:AffectedProvisions><u:Section Ref="section-98-2-a" FoundRef="section-98-2">s. 98(2)(a)</u:Section></u:AffectedProvisions></u:UnappliedEffect>
<u:UnappliedEffect RequiresApplied="true"><u:AffectedProvisions><u:Section Ref="section-9" FoundRef="section-9">s. 9</u:Section></u:AffectedProvisions></u:UnappliedEffect>
<u:UnappliedEffect RequiresApplied="true"><u:AffectedProvisions>Act</u:AffectedProvisions></u:UnappliedEffect></u:UnappliedEffects></u:Metadata>
<Body RestrictStartDate="2026-10-30"><P1group RestrictStartDate="2014-01-31" RestrictEndDate="2026-04-06"><Title> General.</Title><P1 id="section-98"><Pnumber>98</Pnumber><P1para>
<P2 id="section-98-1"><Pnumber>1</Pnumber><P2para><Text>It is for the <Addition>employer</Addition> to show the reason.</Text>
<P3 id="section-98-1-a"><Pnumber>a</Pnumber><P3para><Text>the first reason</Text></P3para></P3></P2para></P2></P1para></P1></P1group></Body></Legislation>"""


def test_official_xml_uses_the_dates_and_changes_of_the_provision_not_the_act():
    parsed = legal.parse_legislation(REAL_SHAPE)
    assert parsed["sections"] == [{"section": "s. 98 General", "text": "(1) It is for the employer to show the reason.\n(a) the first reason"}]
    assert (str(parsed["effective_from"]), str(parsed["effective_to"])) == ("2014-01-31", "2026-04-05")
    assert parsed["note"] == "legislation.gov.uk lists 1 change(s) to this text that it has not yet applied. 1 change(s) to the whole instrument or a range of provisions may also affect it"


def test_official_xml_labels_regulations_and_warns_about_law_not_in_force():
    xml = REAL_SHAPE.replace(b'id="section-98"', b'id="regulation-98"').replace(b'<P1group ', b'<P1group Status="Prospective" ')
    parsed = legal.parse_legislation(xml)
    assert parsed["sections"][0]["section"] == "reg. 98 General" and parsed["note"].startswith("1 of these provisions are not yet in force")
    assert legal._label("schedule-1-paragraph-4", "4", "") == "Sch. 1 para. 4"
