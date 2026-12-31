# ADR-0016 The look of the app, the hearing panel and My Day
Asked for by the owner on 31 December 2026: a better look for the whole app, a hearing panel that looks better and holds more to help with the hearing, and a better My Day.

**The design system stays.** The colours, typefaces and rules of UI_DESIGN_SYSTEM.md are kept. What changed is how they are used: page titles are in Source Serif 4, mint is kept for what can be done or is current, names of records are in the text colour, and the menu is in groups with the same order as before.

**The typeface says what is spoken.** In a script, words to read aloud are in Source Serif 4. Prompts that only the chair should see are not. The words beside each part still say the same, so nothing depends on the typeface.

**A large screen shows everything at once.** The owner has a 32 inch screen and wants to need only the panel and the Teams video. From 1240 by 600 the five views stand side by side, and from 2000 wide in four columns. The panel opens over the right 70% of a screen that is at least 1880 wide, and leaves at least 640 for the call. Smaller windows keep one view at a time.

**Recording stays outside the panel.** The panel may read the recording state but not start or stop it. That limit was there before and was not changed.

**The panel shows what is already on file.** Case, Evidence and Notes use records that Stratum already had, for this one case, through existing addresses. They are asked for when the panel opens, so they stay readable if the connection drops. Nothing in them leads away from the panel.

**What AI found is never shown as settled.** Points come with their passage, or say that they are unsupported, and say whether the chair has checked them. Points for and against are both listed. None says what the outcome should be or judges a person.

**"What if" is fixed text.** It is written into the app and is the same for every hearing, so it needs no AI and works offline. It says that it is general wording and not legal advice.

**The clock shows the real time.** Before, it counted from the moment the panel was opened, which was not the length of the hearing. Now the time since **Start** is shown beside it. Breaks are included, because no record of them is kept.

**My Day has no scores.** What comes next stands first, then the day, priorities by when they are due, and hearings with the state of their script. Every number counts records that exist.

**Not chosen:** a separate window for evidence, because it would need its own protection from screen sharing; and new tables or addresses, because none were needed.
