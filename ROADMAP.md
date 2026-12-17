# Calendar roadmap

## Data fixes belong on the REVIEW page (Hunter, 2026-12-17)

The calendar shows what the listings say. Gaps in prices, wrong details, wrong ticket links and
typos are fixed at the source, by the person who runs each show, through the REVIEW page. The
calendar code should not patch them one by one. Future work on data quality goes into getting the
REVIEW page to show these problems to Hunter's colleagues and let them fix their own shows.

### Snapshot, live calendar on 2026-12-17

Checked at 1440 px and 500 px wide. These are the cases the REVIEW page should catch:

1. **Missing price or FREE line:** SECRET SHOW ??? (Dec 17), No Fun New Years Eve Bash (Dec 31),
   Twin Peaks Night w/ DJ Dentalwork (Feb 24 2027), and the Valentine's Week nights (Feb 14, 17, 18,
   19 and 21) have no price and no FREE chip.
2. **Price with no ticket link:** Pony in the Pancake Annual Holiday Show (Dec 26) shows $10 with no
   TICKETS button, while nearby shows have an Eventbrite price and button.
3. **Wrong ticket link:** Hellseeker Goth Nite on Jan 29 2027 links to the Dec 18 Hellseeker Goth
   Night w/ MODELE Eventbrite page.
4. **Listings that are not shows:** "CLOSED FOR WINTER BREAK" lists as a show on Jan 1 at 12 PM;
   "Valentine's Week" lists five times with no details, two of them at 12 PM.
5. **Typos:** for example "BYO Vinly Night" (Jan 18 2027).

### What the REVIEW page needs for this

- A per-show list of problems like the ones above (no price, price but no tickets, ticket link that
  points at another night's event, a closure or placeholder listed as a show, likely typos).
- A way for the person who runs a show to see only their own shows and fix them at the source
  (Squarespace listing or Eventbrite event), so the next calendar build picks the fix up.
- Sold-out status: the calendar already reads it from each show's public Eventbrite page at build
  time. Later, the Eventbrite API (`GET /v3/events/{id}/?expand=ticket_availability`, field
  `ticket_availability.is_sold_out`) can give the same answer, which needs the organizer's private
  token kept as a repo secret.

### Known limit

On this test branch the refresh workflow runs on each push only (GitHub runs schedules from a
repo's default branch), so sold-out and price changes reach the page when something is pushed. In a
calendar-only repo the daily 5:15 AM run would pick them up.
