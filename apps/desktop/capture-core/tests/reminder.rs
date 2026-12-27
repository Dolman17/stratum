use capture_core::reminder::{Answers, Reminder};
use jiff::Timestamp;

fn at(text: &str) -> Timestamp {
    text.parse().unwrap()
}
fn new() -> (Reminder, Answers) {
    (Reminder::default(), Answers::default())
}

#[test]
fn starts_at_nine_in_london_with_an_hour_between_reminders() {
    let (r, _) = new();
    assert_eq!((r.enabled, r.time.as_str(), r.zone.as_str(), r.snooze_minutes), (true, "09:00", "Europe/London", 60));
}

#[test]
fn nine_in_london_follows_summer_time() {
    let (r, a) = new();
    // Winter: 09:00 is 09:00 UTC.
    assert!(!r.due(&a, at("2026-01-15T08:59:59Z")) && r.due(&a, at("2026-01-15T09:00:00Z")));
    // Summer: 09:00 is 08:00 UTC.
    assert!(!r.due(&a, at("2026-07-15T07:59:59Z")) && r.due(&a, at("2026-07-15T08:00:00Z")));
    // The days on which the clocks change, 29 March and 25 October 2026.
    assert!(!r.due(&a, at("2026-03-29T07:59:59Z")) && r.due(&a, at("2026-03-29T08:00:00Z")));
    assert!(!r.due(&a, at("2026-10-25T08:59:59Z")) && r.due(&a, at("2026-10-25T09:00:00Z")));
}

#[test]
fn a_time_that_the_clock_change_skips_still_gets_a_reminder() {
    let (mut r, a) = new();
    r.time = "01:30".into();
    assert!(!r.due(&a, at("2026-03-29T00:59:00Z")) && r.due(&a, at("2026-03-29T01:30:00Z")));
}

#[test]
fn the_computers_own_zone_does_not_matter_but_the_chosen_one_does() {
    let (mut r, a) = new();
    r.zone = "America/New_York".into();
    assert!(!r.due(&a, at("2026-01-15T13:59:00Z")) && r.due(&a, at("2026-01-15T14:00:00Z")));
}

#[test]
fn a_computer_that_was_off_or_asleep_at_nine_reminds_later_that_day() {
    let (r, a) = new();
    assert!(r.due(&a, at("2026-01-15T16:40:00Z")));
    // Several days off gives one reminder, not one for each day.
    let (r, mut a) = new();
    a.skip(&r, at("2026-01-10T09:00:00Z"));
    assert!(r.due(&a, at("2026-01-15T11:00:00Z")));
    a.skip(&r, at("2026-01-15T11:00:00Z"));
    assert!(!r.due(&a, at("2026-01-15T11:01:00Z")));
}

#[test]
fn no_ends_it_for_today_and_asks_again_tomorrow_at_nine() {
    let (r, mut a) = new();
    a.skip(&r, at("2026-01-15T09:00:05Z"));
    assert!(!r.due(&a, at("2026-01-15T09:01:00Z")) && !r.due(&a, at("2026-01-15T23:59:59Z")) && !r.due(&a, at("2026-01-16T08:59:59Z")));
    assert!(r.due(&a, at("2026-01-16T09:00:00Z")));
    assert_eq!(r.next(&a, at("2026-01-15T10:00:00Z")), Some(at("2026-01-16T09:00:00Z")));
}

#[test]
fn later_asks_again_after_an_hour_as_often_as_wanted() {
    let (r, mut a) = new();
    for hour in 9..14 {
        let now = at(&format!("2026-01-15T{hour:02}:00:00Z"));
        assert!(r.due(&a, now), "{hour}");
        a.later(&r, now);
        assert!(!r.due(&a, at(&format!("2026-01-15T{hour:02}:59:59Z"))), "{hour}");
    }
    a.skip(&r, at("2026-01-15T14:00:00Z"));
    assert!(!r.due(&a, at("2026-01-15T15:00:00Z")), "skipping ends the snooze");
}

#[test]
fn a_snooze_that_ends_during_sleep_is_due_on_waking() {
    let (r, mut a) = new();
    a.later(&r, at("2026-01-15T09:00:00Z"));
    assert!(r.due(&a, at("2026-01-15T17:30:00Z")));
}

#[test]
fn a_snooze_does_not_carry_into_the_next_day() {
    let (r, mut a) = new();
    a.later(&r, at("2026-01-15T23:30:00Z"));
    assert!(!r.due(&a, at("2026-01-16T00:30:00Z")) && !r.due(&a, at("2026-01-16T08:00:00Z")));
    assert!(r.due(&a, at("2026-01-16T09:00:00Z")));
}

#[test]
fn the_snooze_length_can_be_changed() {
    let (mut r, mut a) = new();
    r.snooze_minutes = 15;
    a.later(&r, at("2026-01-15T09:00:00Z"));
    assert!(!r.due(&a, at("2026-01-15T09:14:59Z")) && r.due(&a, at("2026-01-15T09:15:00Z")));
}

#[test]
fn a_finished_backup_answers_todays_reminder_but_an_early_one_does_not() {
    let (r, mut a) = new();
    a.finished(&r, at("2026-01-15T07:00:00Z"));
    assert!(r.due(&a, at("2026-01-15T09:00:00Z")));
    a.finished(&r, at("2026-01-15T09:10:00Z"));
    assert!(!r.due(&a, at("2026-01-15T12:00:00Z")) && r.due(&a, at("2026-01-16T09:00:00Z")));
}

#[test]
fn turned_off_means_never() {
    let (mut r, a) = new();
    r.enabled = false;
    assert!(!r.due(&a, at("2026-01-15T12:00:00Z")) && r.next(&a, at("2026-01-15T12:00:00Z")).is_none());
}

#[test]
fn settings_that_cannot_work_are_refused() {
    let good = Reminder::default();
    assert!(good.check().is_ok());
    for bad in [
        Reminder { time: "25:00".into(), ..good.clone() },
        Reminder { time: "9".into(), ..good.clone() },
        Reminder { zone: "Europe/Lundon".into(), ..good.clone() },
        Reminder { snooze_minutes: 0, ..good.clone() },
        Reminder { snooze_minutes: 100_000, ..good.clone() },
    ] {
        assert!(bad.check().is_err(), "{bad:?}");
    }
}
