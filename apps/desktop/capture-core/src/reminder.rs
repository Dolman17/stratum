//! When to ask about a backup. It only compares clock times, so sleep, a restart or a clock change cannot lose or repeat a reminder.
use crate::{Error, Result};
use jiff::{SignedDuration, Timestamp, ToSpan, ZonedDateTime, civil, tz::TimeZone};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Reminder {
    pub enabled: bool,
    pub time: String,
    pub zone: String,
    pub snooze_minutes: u32,
}
impl Default for Reminder {
    fn default() -> Self {
        Self { enabled: true, time: "09:00".into(), zone: "Europe/London".into(), snooze_minutes: 60 }
    }
}

/// What the person last answered.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Answers {
    /// The day that needs no more reminders.
    done: Option<civil::Date>,
    snoozed: Option<Snooze>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
struct Snooze {
    day: civil::Date,
    until: Timestamp,
}

impl Reminder {
    pub fn check(&self) -> Result<()> {
        if self.clock().is_none() {
            return Err(Error::invalid("Enter the reminder time as hours and minutes, such as 09:00"));
        }
        if TimeZone::get(&self.zone).is_err() {
            return Err(Error::invalid("Choose a time zone from the list"));
        }
        if !(5..=720).contains(&self.snooze_minutes) {
            return Err(Error::invalid("Later can wait between 5 minutes and 12 hours"));
        }
        Ok(())
    }

    fn clock(&self) -> Option<civil::Time> {
        civil::Time::strptime("%H:%M", &self.time).ok().filter(|_| self.time.len() == 5)
    }

    fn local(&self, now: Timestamp) -> ZonedDateTime {
        now.to_zoned_datetime(TimeZone::get(&self.zone).unwrap_or(TimeZone::UTC))
    }

    /// The reminder's moment on that day. If the clocks skip it, it moves forward by the length of the gap.
    fn moment(&self, local: &ZonedDateTime, day: civil::Date) -> Option<Timestamp> {
        day.to_datetime(self.clock()?).to_zoned_datetime(local.time_zone().clone()).ok().map(|z| z.timestamp())
    }

    pub fn due(&self, a: &Answers, now: Timestamp) -> bool {
        self.next(a, now).is_some_and(|at| at <= now)
    }

    /// The next reminder. A time that has passed means that it is due now.
    pub fn next(&self, a: &Answers, now: Timestamp) -> Option<Timestamp> {
        if !self.enabled {
            return None;
        }
        let local = self.local(now);
        let today = local.date();
        if a.done == Some(today) {
            return self.moment(&local, today.tomorrow().ok()?);
        }
        // A snooze belongs to its own day. At midnight the next day's reminder takes over.
        match &a.snoozed {
            Some(s) if s.day == today && self.local(s.until).date() == today => Some(s.until),
            Some(s) if s.day == today => self.moment(&local, today.tomorrow().ok()?),
            _ => self.moment(&local, today),
        }
    }
}

impl Answers {
    /// "No, skip today".
    pub fn skip(&mut self, r: &Reminder, now: Timestamp) {
        *self = Self { done: Some(r.local(now).date()), snoozed: None };
    }

    /// "Later". It can be chosen as often as wanted.
    pub fn later(&mut self, r: &Reminder, now: Timestamp) {
        let until = now + SignedDuration::from_mins(i64::from(r.snooze_minutes));
        self.snoozed = Some(Snooze { day: r.local(now).date(), until });
    }

    /// A verified backup answers today's reminder once its time has come. One made earlier in the day does not.
    pub fn finished(&mut self, r: &Reminder, now: Timestamp) {
        let local = r.local(now);
        if r.moment(&local, local.date()).is_some_and(|at| now >= at) {
            self.skip(r, now);
        }
    }
}

/// How long an unfinished download can continue before a new backup is made instead.
pub(crate) fn recent(made: Timestamp, now: Timestamp) -> bool {
    now - 2.hours() < made
}
