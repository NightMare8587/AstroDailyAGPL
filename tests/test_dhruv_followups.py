"""Follow-ups: noticing an event in the normal reply, asking first, the two messages, and forgetting it again."""
import json
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from astrodaily.chat import dhruv, followups as F
from astrodaily.chat.llm import LlmResult
from astrodaily.config import get_settings
from astrodaily.models import ChatMessage, ChatUsage, DeviceToken, DhruvFollowup, NotificationLog, Place, User, utcnow
from astrodaily.notify import dispatch
from astrodaily.notify.followups import BODY, run_followups_once

from test_chat import FakeLlm, api, convo, login, profile, ready, say, sse, stream, use_llm  # noqa: F401
from test_dhruv import welcome
from test_notifications import TOKEN_B, FakeSender, db, mk, run  # noqa: F401

IST = ZoneInfo("Asia/Kolkata")
TODAY = date(2026, 12, 31)
URL = "/v1/me/dhruv/followups"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("DHRUV_FOLLOWUPS_ENABLED", "true")
    get_settings.cache_clear()


def local_today():
    return datetime.now(IST).date()


def marker(kind="interview", label="job interview", day=None, **more):
    day = day or local_today() + timedelta(days=2)
    return f'\n<<FOLLOWUP_EVENT {json.dumps({"kind": kind, "label": label, "date": str(day), **more}, ensure_ascii=False)}>>'


class Pieces(FakeLlm):
    """Streams a few characters at a time, so the marker arrives in parts."""
    size = 3

    def stream(self, system, turns):
        text = self.generate(system, turns).text
        for n in range(0, len(text), self.size):
            yield text[n:n + self.size]
        yield LlmResult(text=text.strip(), model="fake-model")


# ---------------------------------------------------------------- the marker never shows

GOOD = '{"kind": "exam", "label": "maths exam", "date": "2027-01-05"}'


@pytest.mark.parametrize("raw, shown", [
    (f"All the best!\n<<FOLLOWUP_EVENT {GOOD}>>", "All the best!"),
    (f"All the best!\n\n```\n<<FOLLOWUP_EVENT {GOOD}>>\n```", "All the best!"),
    (f"All the best!\n**<<followup_event {GOOD} >>**", "All the best!"),
    (f"All the best! FOLLOWUP_EVENT {GOOD}", "All the best!"),
    (f"All the best!\n<FOLLOWUP_EVENT {GOOD}>", "All the best!"),
    ('All the best!\n<<FOLLOWUP_EVENT {"kind": "exam", "lab', "All the best!"),
    ("All the best!\n<<FOLLOWUP_EVENT none>>", "All the best!"),
    ("All the best!\n<<", "All the best!"),
    (f"<<FOLLOWUP_EVENT {GOOD}>>\nAll the best!", "\nAll the best!"),
    (f"One.\n<<FOLLOWUP_EVENT {GOOD}>>\nTwo.", "One.\nTwo."),
    ("शुभकामनाएँ! 3 < 5 [ok] (yes) *hm* follow up on it, of", "शुभकामनाएँ! 3 < 5 [ok] (yes) *hm* follow up on it, of"),
])
def test_the_marker_is_cut_out_however_it_is_split(raw, shown):
    assert F.split_marker(raw)[0].rstrip() == shown
    for size in (1, 2, 3, 7, 1000):
        f, out = F.MarkerFilter(), ""
        for n in range(0, len(raw), size):
            out += f.feed(raw[n:n + size])
            assert shown.startswith(out), out
        assert out + f.finish() == shown


# ---------------------------------------------------------------- checking it

def note(**changes):
    return json.dumps({"kind": "interview", "label": "job interview", "date": "2027-01-02", **changes})


@pytest.mark.parametrize("bad", [
    "", "none", "{", "{}", "[1]", '"x"', "{" * 5000, note(kind="wedding"), note(kind=None), note(kind=["exam"]), note(label=""),
    note(label=7), note(label="x" * 61), note(label="see https://x.y"), note(label="<b>hi</b>"), note(label="call 9876543210"),
    note(label="..."), note(label="a fatal accident"), note(date="2027-13-01"), note(date="Friday"), note(date=None), note(date=20270102),
    note(date="2026-12-31"), note(date="2026-12-30"), note(date="2027-03-02"), note(date="२०२७-०१-०२"), note(end_date="2027-01-01"),
    note(end_date="soon"), note(end_date="2027-05-01"),
])
def test_anything_wrong_in_the_marker_is_ignored(bad):
    assert F.parse_event(bad, TODAY) is None


def test_the_edges_of_what_is_allowed():
    assert F.parse_event(note(date="2027-01-01"), TODAY).day == date(2027, 1, 1)
    assert F.parse_event(note(date="2027-03-01"), TODAY).day == TODAY + timedelta(days=60)
    e = F.parse_event(note(label="  x" + "y" * 59, end_date="2027-01-04"), TODAY)
    assert len(e.label) == 60 and e.end == date(2027, 1, 4)
    assert F.parse_event(note(label="दिल्ली का इंटरव्यू", end_date="2027-01-02"), TODAY).end is None


EXCLUDED = {
    "health": ["my surgery is on Friday", "doctor on Monday", "कल अस्पताल जाना है", "kal doctor ke paas jana hai", "परसों ऑपरेशन है", "blood test tomorrow",
               "tumour removal on Friday", "Dad's bypass is on Monday", "angioplasty tomorrow", "kidney stone on Friday", "lasik next week",
               "heart test on Monday", "कल एंजियोप्लास्टी है", "परसों किडनी वाला काम है"],
    "pregnancy": ["my due date is 5 January", "IVF on Monday", "I'm due on the 5th", "we are expecting next month", "अगले हफ़्ते डिलीवरी है"],
    "death": ["my uncle's funeral is tomorrow", "कल तेरहवीं है", "barsi is on Sunday"],
    "legal": ["court hearing on Friday", "meeting my lawyer tomorrow", "कल कोर्ट में पेशी है", "divorce papers on Monday", "property dispute on Friday",
              "Dad's will is on Monday", "signing my will tomorrow", "inheritance papers on Friday", "कल वसीयत पढ़ी जाएगी", "kal talaq ki baat"],
    "self-harm": ["I want to die on Friday", "मैं कल मर जाऊँ"],
    "abuse": ["he beats me and is back on Monday", "कल फिर मारपीट होगी"],
    "child": ["my son's exam is on Friday", "मेरी बेटी का इंटरव्यू कल है", "bacche ka exam kal hai", "parent-teacher meeting tomorrow", "my kids travel next week"],
}


@pytest.mark.parametrize("text", [t for texts in EXCLUDED.values() for t in texts])
def test_excluded_topics_never_become_a_follow_up(text):
    good = note(date="2027-01-02")
    assert F.find_event([good], text, [], "All the best!", TODAY) is None
    assert F.find_event([good], "it is on Friday", [text], "All the best!", TODAY) is None      # said just before
    assert F.find_event([note(label=text[:60])], "it is on Friday", [], "All the best!", TODAY) is None  # in the label


@pytest.mark.parametrize("text", ["my interview is on Friday", "कल मेरा इंटरव्यू है", "kal mera exam hai", "flight on 5 jan", "अगले हफ़्ते दिल्ली जा रहा हूँ",
                                  "bachelor party next week", "I will travel on Friday", "my boss will meet me tomorrow", "the interview will be on Friday",
                                  "a heart-to-heart talk on Sunday", "I'm due to fly on Monday", "expecting a call on Friday", "project due on Friday"])
def test_ordinary_events_pass(text):
    assert F.find_event([note()], text, ["hi"], "All the best!", TODAY)


def test_no_day_in_the_message_means_no_offer():
    assert F.find_event([note()], "what about my career?", ["my interview is on Friday"], "Your chart...", TODAY) is None


# ---------------------------------------------------------------- in the chat

def rows(api):  # noqa: F811
    with api.session_factory() as s:
        return s.scalars(select(DhruvFollowup)).all()


@pytest.mark.parametrize("post", [say, stream])
def test_an_event_is_offered_with_the_reply_in_one_model_call(ready, on, post):  # noqa: F811
    api, h = ready
    llm = use_llm(Pieces("All the best!" + marker()))
    cid = welcome(api, h).json()["conversation_id"]
    r = post(api, h, cid, text="My interview is in 2 days")
    assert r.status_code == 200 and "FOLLOWUP" not in r.text and "<<" not in r.text
    if post is stream:
        events = sse(r)
        assert [k for k, _ in events if k == "replace"] == []
        assert "".join(d["text"] for k, d in events if k == "delta") == "All the best!"
        body = events[-1][1]
    else:
        body = r.json()
    f, = rows(api)
    assert body["reply"]["text"] == "All the best!" and body["followup"] == {
        "id": str(f.id), "label": "job interview", "kind": "interview", "date": str(local_today() + timedelta(days=2))}
    assert f.status == "offered" and len(llm.calls) == 1
    system = llm.calls[0][0]
    assert f"today is {local_today():%A} {local_today()}" in system and "NEVER add it for anything about health" in system
    messages = api.get(f"/v1/chat/conversations/{cid}", headers=h).json()["messages"]
    assert all("FOLLOWUP" not in m["text"] for m in messages)


@pytest.mark.parametrize("post", [say, stream])
@pytest.mark.parametrize("tail", ["\n<<FOLLOWUP_EVENT {broken", marker(kind="wedding"), marker(day=date(2020, 1, 1)), marker(label="my surgery")])
def test_a_bad_marker_leaves_the_reply_alone(ready, on, post, tail):  # noqa: F811
    api, h = ready
    use_llm(Pieces("All the best!" + tail))
    cid = welcome(api, h).json()["conversation_id"]
    r = post(api, h, cid, text="My interview is on Friday")
    body = sse(r)[-1][1] if post is stream else r.json()
    assert body["reply"]["text"] == "All the best!" and "followup" not in body and not rows(api)


@pytest.mark.parametrize("post", [say, stream])
def test_a_reply_that_is_only_the_marker_is_written_once_more(ready, on, post):  # noqa: F811
    api, h = ready
    llm = use_llm(Pieces(marker(), "Good luck on Friday!"))
    cid = welcome(api, h).json()["conversation_id"]
    r = post(api, h, cid, text="My interview is on Friday")
    body = sse(r)[-1][1] if post is stream else r.json()
    assert body["reply"]["text"] == "Good luck on Friday!" and body["followup"]["kind"] == "interview"
    assert "UPCOMING EVENTS" not in llm.calls[1][0]


def test_no_offer_when_the_tone_check_swapped_the_reply(ready, on):  # noqa: F811
    api, h = ready
    use_llm(Pieces("A fatal day." + marker(), "Another fatal day."))
    cid = welcome(api, h).json()["conversation_id"]
    r = say(api, h, cid, text="My interview is on Friday").json()
    assert r["reply"]["source"] == "fallback" and "followup" not in r and not rows(api)


def test_switched_off_nothing_is_asked_of_the_model_offered_or_sent(ready):  # noqa: F811
    api, h = ready
    llm = use_llm(Pieces("All the best!"))
    cid = welcome(api, h).json()["conversation_id"]
    assert "followup" not in say(api, h, cid, text="My interview is on Friday").json()
    assert "UPCOMING EVENTS" not in llm.calls[0][0]
    with api.session_factory() as s:
        u = s.scalar(select(User))
        add(s, u, status="accepted", day=date(2025, 11, 5))
        sender = FakeSender()
        assert run_followups_once(s, sender, now=at(8, 5)).sent == 0 and not sender.calls


def test_only_in_dhruvs_chat_and_not_for_someone_who_wants_nothing(ready, on):  # noqa: F811
    api, h = ready
    llm = use_llm(Pieces("All the best!"))
    say(api, h, convo(api, h), text="My interview is on Friday")
    cid = welcome(api, h).json()["conversation_id"]
    api.put("/v1/me/notifications", headers=h, json={"dhruv_frequency": "off"})
    say(api, h, cid, text="My interview is on Friday")
    assert all("UPCOMING EVENTS" not in system for system, _ in llm.calls)


def test_the_same_event_twice_is_one_row_and_an_accepted_one_is_not_offered_again(ready, on):  # noqa: F811
    api, h = ready
    use_llm(Pieces("Good luck!" + marker(), "Good luck!" + marker(label="interview at the bank"), "Good luck!" + marker()))
    cid = welcome(api, h).json()["conversation_id"]
    ids = [say(api, h, cid, text="interview on Friday").json()["followup"]["id"] for _ in range(2)]
    assert ids[0] == ids[1] and len(rows(api)) == 1
    assert api.post(f"{URL}/{ids[0]}/accept", headers=h).json()["status"] == "accepted"
    assert "followup" not in say(api, h, cid, text="interview on Friday").json() and len(rows(api)) == 1


def test_list_accept_delete_and_who_may(ready, on):  # noqa: F811
    api, h = ready
    use_llm(Pieces("Good luck!" + marker(label="बैंक का इंटरव्यू")))
    cid = welcome(api, h, "hi").json()["conversation_id"]
    offered = say(api, h, cid, text="कल मेरा इंटरव्यू है", lang="hi").json()["followup"]
    assert api.get(URL).status_code == 401
    assert api.get(URL, headers=h).json() == {"items": [{**offered, "status": "offered"}]}
    other = login(api, "bob")
    one = f"{URL}/{offered['id']}"
    assert api.get(URL, headers=other).json() == {"items": []}
    assert api.post(one + "/accept", headers=other).status_code == 404 and api.delete(one, headers=other).status_code == 404
    assert api.post(f"{URL}/{uuid.uuid4()}/accept", headers=h).status_code == 404
    for _ in range(2):
        assert api.post(one + "/accept", headers=h).json() == {**offered, "status": "accepted"}
    exported, = api.get("/v1/me/export", headers=h).json()["dhruv_followups"]
    assert exported["label"] == "बैंक का इंटरव्यू" and exported["status"] == "accepted"
    assert api.delete(one, headers=h).status_code == 204 and api.delete(one, headers=h).status_code == 404
    assert not rows(api)


def test_deleting_the_chat_or_the_account_removes_them(ready, on):  # noqa: F811
    api, h = ready
    use_llm(Pieces("Good luck!" + marker()))
    for path in ("chat", "account"):
        cid = welcome(api, h).json()["conversation_id"]
        say(api, h, cid, text="interview on Friday")
        assert len(rows(api)) == 1
        api.delete(f"/v1/chat/conversations/{cid}" if path == "chat" else "/v1/me", headers=h)
        assert not rows(api)


def test_at_most_ten_accepted_and_old_offers_are_gone(ready, on):  # noqa: F811
    api, h = ready
    welcome(api, h)
    with api.session_factory() as s:
        u = s.scalar(select(User))
        for n in range(1, 11):
            add(s, u, day=local_today() + timedelta(days=n), status="accepted")
        add(s, u, day=local_today() - timedelta(days=3), status="accepted")  # over: does not take a place
        extra = add(s, u, kind="exam", day=local_today() + timedelta(days=1)).id
        old = add(s, u, kind="move", day=local_today() + timedelta(days=9), created=utcnow() - timedelta(days=7, minutes=1)).id
    assert api.post(f"{URL}/{extra}/accept", headers=h).status_code == 409
    assert api.post(f"{URL}/{old}/accept", headers=h).status_code == 404
    items = api.get(URL, headers=h).json()["items"]
    assert str(old) not in {i["id"] for i in items}
    api.delete(f"{URL}/{next(i['id'] for i in items if i['status'] == 'accepted' and i['date'] > str(local_today()))}", headers=h)
    assert api.post(f"{URL}/{extra}/accept", headers=h).status_code == 200


def test_two_yes_at_once_cannot_both_take_the_last_place(ready, on, engine):  # noqa: F811
    if engine.dialect.name != "postgresql":
        pytest.skip("needs real row locks")
    api, h = ready
    welcome(api, h)
    with api.session_factory() as s:
        u = s.scalar(select(User))
        for n in range(1, 10):
            add(s, u, day=local_today() + timedelta(days=n), status="accepted")
        ids = [add(s, u, kind=k, day=local_today() + timedelta(days=1)).id for k in ("exam", "move", "travel")]
    codes, gate = [], threading.Barrier(3)

    def yes(i):
        gate.wait()
        codes.append(api.post(f"{URL}/{i}/accept", headers=h).status_code)
    threads = [threading.Thread(target=yes, args=(i,)) for i in ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409, 409]


# ---------------------------------------------------------------- sending

def at(h, m, day=5, month=11, tz=IST):
    return datetime(2025, month, day, h, m, tzinfo=tz).astimezone(timezone.utc)


def add(s, u, kind="interview", label="job interview", day=date(2025, 11, 5), end=None, status="offered", created=None):
    conv = dhruv.ensure_conversation(s, u.id, u.profiles[0])
    s.flush()
    f = DhruvFollowup(user_id=u.id, conversation_id=conv.id, kind=kind, label=label, event_date=day, end_date=end, status=status,
                      created_at=created or (utcnow() if day.year > 2025 else datetime(2025, 11, 1, tzinfo=timezone.utc)))
    s.add(f)
    s.commit()
    return f


def person(db, **kw):  # noqa: F811
    u = mk(db, **kw)
    u.devices[0].dhruv = True
    db.commit()
    return u


def wrote(db, text, when):  # noqa: F811
    db.scalar(select(DhruvFollowup))
    conv = db.scalar(select(DhruvFollowup.conversation_id))
    db.add(ChatMessage(conversation_id=conv, role="user", text=text, lang="en", source="user", created_at=when))
    db.commit()


def sent_at(db, when, sender=None):  # noqa: F811
    return run_followups_once(db, sender or FakeSender(), now=when).sent


@pytest.mark.parametrize("lang, body, label", [("en", "Dhruv has a question for you", "job interview"),
                                               ("hi", "ध्रुव आपसे कुछ पूछना चाहता है", "बैंक का इंटरव्यू")])
def test_good_luck_in_the_morning_and_the_question_in_the_evening(db, on, lang, body, label):  # noqa: F811
    u = person(db, language=lang)
    add(db, u, status="accepted", label=label)
    s = FakeSender()
    assert [sent_at(db, at(h, m), s) for h, m in ((7, 55), (8, 5), (8, 10), (18, 55), (19, 0), (19, 5))] == [0, 1, 0, 0, 1, 0]
    assert sent_at(db, at(8, 5, day=6), s) == 0 and sent_at(db, at(19, 5, day=6), s) == 0
    for _, push in s.calls:
        assert push.title == "Dhruv" and push.body == push.data["body"] == body and push.data_only
        assert push.data["type"] == "followup" and label not in str(push) and "interview" not in str(push).lower()
    messages = db.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
    assert all(label in m.text and m.text.endswith("?") and len(m.chips) >= 2 and m.lang == lang for m in messages)
    assert [r.template.split(":")[0] for r in db.scalars(select(NotificationLog).order_by(NotificationLog.id))] == [
        "followup_luck", "followup_ask"]


def test_only_what_was_accepted_and_only_on_phones_with_dhruv(db, on):  # noqa: F811
    u = person(db)
    f = add(db, u)
    assert sent_at(db, at(8, 5)) == 0
    f.status, u.devices[0].dhruv = "accepted", False
    db.commit()
    assert sent_at(db, at(8, 5)) == 0
    u.devices[0].dhruv = True
    db.commit()
    assert sent_at(db, at(8, 5)) == 1


@pytest.mark.parametrize("kind, end, ask_day", [("travel", None, 6), ("travel", date(2025, 11, 8), 9), ("other", date(2025, 11, 7), 8)])
def test_after_a_trip_or_several_days_he_asks_the_next_day_at_eleven(db, on, kind, end, ask_day):  # noqa: F811
    add(db, person(db), kind=kind, label="Goa", end=end, status="accepted")
    hits = [(d, h) for d in range(5, 11) for h in (8, 11, 19) if sent_at(db, at(h, 1, day=d))]
    assert hits == [(5, 8), (ask_day, 11)]


def test_the_home_city_and_a_clock_change(db, on):  # noqa: F811
    ny = ZoneInfo("America/New_York")
    db.add(Place(id=1, name="New York", country_code="US", latitude=40.7, longitude=-74.0, population=1, timezone=ny.key))
    db.flush()
    u = person(db)
    u.home_place_id = 1
    db.commit()
    for day in (1, 2, 3):  # the clocks go back in the night to 2 November 2025
        add(db, u, day=date(2025, 11, day), status="accepted", created=datetime(2025, 10, 30, tzinfo=timezone.utc))
        assert sent_at(db, at(7, 59, day=day, tz=ny)) == 0 and sent_at(db, at(8, 0, day=day, tz=ny)) == 1
        assert sent_at(db, at(18, 59, day=day, tz=ny)) == 0 and sent_at(db, at(19, 0, day=day, tz=ny)) == 1
    assert at(8, 0, day=1, tz=ny).hour == 12 and at(8, 0, day=2, tz=ny).hour == 13


def test_they_go_ahead_of_other_messages_within_two_a_day(db, on, monkeypatch):  # noqa: F811
    u = person(db)
    db.add(DeviceToken(user_id=u.id, token=TOKEN_B, platform="android"))
    add(db, u, status="accepted")
    s = FakeSender()
    assert run(db, s, at(7, 35)).sent == 1  # the older phone gets its daily message; Dhruv keeps both places
    assert [t for t, _ in s.calls] == [TOKEN_B]
    assert sent_at(db, at(8, 5)) == 1 and run(db, s, at(8, 10)).sent == 0 and sent_at(db, at(19, 5)) == 1
    assert db.scalar(select(func.count(ChatMessage.id))) == 2


def test_two_events_on_one_day_keep_the_questions_and_off_sends_none(db, on):  # noqa: F811
    u = person(db)
    add(db, u, status="accepted")
    add(db, u, kind="exam", label="maths", status="accepted")
    assert sent_at(db, at(8, 5)) == 0 and sent_at(db, at(19, 5)) == 2
    u.notification_prefs.dhruv_frequency = "off"
    add(db, u, day=date(2025, 11, 12), status="accepted")
    assert sent_at(db, at(8, 5, day=12)) == 0 and sent_at(db, at(19, 5, day=12)) == 0


def test_important_sends_both_follow_ups_beside_its_one_message_within_two_a_day(db, on):  # noqa: F811
    from test_dhruv_quiet import send
    u = person(db)
    u.notification_prefs.dhruv_frequency = "important"
    add(db, u, status="accepted")
    assert sent_at(db, at(8, 5)) == 1 and not send(db, u, "x:birthday", 5, hour=10) and sent_at(db, at(19, 5)) == 1
    add(db, u, kind="travel", label="Goa", day=date(2025, 11, 9), status="accepted")  # one on the 9th, one on the 10th
    for day, hour in ((9, 8), (10, 11)):
        assert send(db, u, "x:birthday", day, hour=7) and not send(db, u, "x:period", day, hour=7)
        assert sent_at(db, at(hour, 5, day=day)) == 1
        assert not send(db, u, "th:Sat:in", day, hour=20)


@pytest.mark.parametrize("frequency, fasts_sent", [("daily", 0), ("important", 0), ("off", 2)])
def test_places_kept_for_follow_ups_leave_the_right_room_for_fasts(db, on, frequency, fasts_sent):  # noqa: F811
    from test_dhruv_quiet import send
    u = person(db)
    u.notification_prefs.dhruv_frequency = frequency
    add(db, u, status="accepted")  # good luck and the question are both still to come
    assert sum(send(db, u, f"f:{k}", 5, hour=8) for k in ("ekadashi", "pradosh")) == fasts_sent
    assert sent_at(db, at(19, 5)) == (frequency != "off")


@pytest.mark.parametrize("text, told", [
    ("It went really well!", True), ("the interview was hard", True), ("इंटरव्यू अच्छा रहा", True), ("interview accha gaya", True),
    ("The interview got cancelled", True), ("A bit nervous", False), ("any tips for my interview?", False), ("What suits today?", False)])
def test_he_does_not_ask_what_he_was_already_told(db, on, text, told):  # noqa: F811
    add(db, person(db), status="accepted")
    wrote(db, text, at(14, 0))
    assert sent_at(db, at(19, 5)) == (0 if told else 1)


def test_called_off_before_the_day_and_a_deleted_chat_send_nothing(db, on):  # noqa: F811
    u = person(db)
    add(db, u, status="accepted")
    wrote(db, "It went well at the gym", at(9, 0, day=3))  # before the day: about something else
    assert sent_at(db, at(8, 5)) == 1
    add(db, u, day=date(2025, 11, 10), status="accepted")
    wrote(db, "my interview was moved to Monday", at(9, 0, day=8))
    assert sent_at(db, at(8, 5, day=10)) == 0
    add(db, u, day=date(2025, 11, 12), status="accepted", created=at(9, 0, day=9))
    db.delete(dhruv.conversation(db, u.id))
    db.commit()
    assert sent_at(db, at(8, 5, day=12)) == 0 and not db.scalars(select(ChatMessage)).all()


def test_rows_go_after_seven_days_unanswered_and_thirty_days_after_the_event(db):  # noqa: F811
    u = person(db)
    now = datetime(2025, 11, 20, tzinfo=timezone.utc)
    add(db, u, kind="exam", day=date(2025, 12, 1), created=now - timedelta(days=7))
    keep = {add(db, u, kind="move", day=date(2025, 12, 1), created=now - timedelta(days=6, hours=23)).id,
            add(db, u, day=date(2025, 10, 21), status="accepted").id,
            add(db, u, kind="travel", day=date(2025, 10, 10), end=date(2025, 10, 22), status="accepted").id}
    add(db, u, day=date(2025, 10, 20), status="accepted")
    run_followups_once(db, FakeSender(), now=now, dry_run=True)
    assert db.scalar(select(func.count(DhruvFollowup.id))) == 5
    run_followups_once(db, FakeSender(), now=now)  # also while the feature is off
    assert set(db.scalars(select(DhruvFollowup.id))) == keep


def test_runs_at_the_same_moment_send_once(db, on, engine):  # noqa: F811
    if engine.dialect.name != "postgresql":
        pytest.skip("needs real connections")
    from sqlalchemy.orm import Session
    add(db, person(db), status="accepted")
    sender, gate = FakeSender(), threading.Barrier(4)

    def one():
        with Session(engine) as s:
            gate.wait()
            run_followups_once(s, sender, now=at(8, 5))
    threads = [threading.Thread(target=one) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(sender.calls) == 1 and db.scalar(select(func.count(ChatMessage.id))) == 1


def test_a_failed_send_is_tried_again_with_the_same_words(db, on):  # noqa: F811
    add(db, person(db), status="accepted")
    s = FakeSender("retry")
    sent_at(db, at(8, 5), s)
    s.outcome = "ok"
    assert sent_at(db, at(8, 10), s) == 1 and s.calls[0][1] == s.calls[1][1]
    assert db.scalar(select(func.count(ChatMessage.id))) == 1 and db.scalar(select(func.count(ChatUsage.id))) == 0
