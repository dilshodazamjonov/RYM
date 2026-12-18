# Delever Vision

**Table availability and clearing alerts for self-seating restaurants**

*Product proposal for Delever’s restaurant vision challenge*

Two groups finish lunch at the same time. One takes its tray away. The other leaves plates and cups. The order system shows two completed sales. The occupancy dashboard shows two empty tables. **Only one table needs a staff member.**

Delever Vision uses a fixed dining room camera to spot that difference. It sends the floor team a clearing task, checks whether the table becomes visibly clear, and tells the shift manager which delays keep recurring. The same observations show which tables guests rarely choose even when they are available.

The two-day prototype covers one dining area with two to four tables. It tests whether the camera can save staff unnecessary trips while still catching tables that need attention.

## What the manager sees

### During lunch

> **Table 4 · Window area · 4 seats**  
> Empty for 1 minute. A tray and cups are still visible.  
> **Clear the table** · Claim · View tabletop · Dismiss

Table 8 has already been cleared by its guests. It returns to the available count silently. If nobody clears Table 4, the manager receives one escalation. When the items disappear, the original task closes and the time is recorded.

### After lunch

In this illustrative hour, both tables were occupied for exactly 30 minutes. A report based on occupancy alone would give them identical scores.

```mermaid
gantt
    title One lunch hour at two four-seat tables
    dateFormat HH:mm
    axisFormat %H:%M
    tickInterval 10minute
    todayMarker off
    section Table 4
    Occupied     :active, a1, 12:00, 30m
    Uncleared    :crit, a2, after a1, 12m
    Available    :done, a3, after a2, 18m
    section Table 8
    Occupied     :active, b1, 12:00, 30m
    Available    :done, b2, after b1, 30m
```

Table 4 spent **12 minutes waiting to be cleared**. Table 8 was **available for 30 minutes**. The manager has evidence of a clearing delay at Table 4. Table 8 only warrants a closer look if guests repeatedly choose other tables while it is available.

## Which partner problems come first?

Delever's CEO confirmed that all the concerns below are active problems. Their relative cost and frequency are unknown. **We ranked them for the two-day build** by the likely impact on service, the action available to staff and the evidence the team can collect.

| Rank | Confirmed concern | Operational pain and potential gain | Scope and evidence |
| ---: | --- | --- | --- |
| 1 | Dirty tables and cleaning alerts | A table can sit empty while guests look for seats. An alert directs staff to the right table. | **Build.** Observe departure, remaining items and clearance. |
| 2 | Average time tables are occupied | Combining dining and clearing time hides delays. Separate timings help a manager plan floor coverage. | **Build.** Time each complete seating at the same tables. |
| 3 | Areas guests rarely choose | Low occupancy alone can mislead a manager. Comparing available seats helps decide where to inspect lighting, noise or access. | **Build.** Compare choices among available tables of equal capacity. |
| 4 | Packing accuracy and assembly time | Missing items can lead to refunds. Slow assembly can delay dispatch. | **Defer.** Accuracy needs an itemized ticket linked to visible items before sealing. Timing needs clear start and finish events. |
| 5 | Visitor count and departures without a purchase | Walkouts may reveal a service problem. Reliable counts could guide staffing. | **Defer.** A family of four can place one order. Subtracting receipts from entries would invent three walkouts. Matching visits to orders needs separate evidence. |
| 6 | Dish preparation speed | Late dishes delay the entire order. Kitchen timing can identify bottlenecks. | **Defer.** First check whether the kitchen records preparation start and ready times per dish. |
| 7 | Restroom condition and cleaning requests | A missed cleaning round affects guests immediately. Staff need a reliable signal. | **Separate workflow.** Use a guest request button or staff inspection log. Restrooms are excluded from camera coverage. |
| 8 | Guest mood, satisfaction and share dissatisfied | Managers need to know where service disappoints guests. | **Defer.** Use voluntary ratings and report the response rate alongside the share of negative responses. Facial expressions cannot establish satisfaction. |

Packing errors could be the most expensive problem on this list. Without matched tickets and pre-sealing footage, the team cannot verify a single missing item. The top three concerns share one camera view and one table history. The team can record and hand-check every event in that history.

## When staff get an alert

```mermaid
flowchart TD
    A["Last seated guest leaves"] --> B["Recheck after 15 seconds"]
    B -->|Clear| C["Available, no alert"]
    B -->|View blocked| D["Pause and recheck"]
    B -->|Items remain at 60 s| E["Open one clearing task"]
    E -->|Clear for 5 seconds| F["Close and record delay"]
    E -->|Open for 3 minutes| G["Notify manager once"]
    E -->|Seats in use again| H["Review the turnover"]
```

A table cleared before the one-minute deadline generates no task. An escalation keeps the same task open until the outcome is known.

## Product functionality

### 1. Configure the room

A shift lead loads a recording or connects a fixed camera. They outline each tabletop and seating area, assign a table number, zone and seat count, and save a reference image of the cleared surface with permanent objects in place. Staff can exclude reserved, closed or obstructed tables.

### 2. Show the live floor

The floor view shows a status and timer for each table. Five seconds of seated presence confirms a visit. It runs from the first seated moment until the last guest leaves. A return within the grace period continues the same visit. Short passes and staff reaching across the table do not start visits.

| State | Visible evidence | Staff experience |
| --- | --- | --- |
| Occupied | At least one guest remains seated. | A single visit timer runs for the whole party. |
| Checking | The last seated guest has just left. | Allow time for a brief absence or self-clearing. |
| Needs clearing | The table is vacant and a tray, plate or cup remains. | Show elapsed time and open a task once overdue. |
| Available | Seats are vacant and the surface looks clear. | Add the table to the available count. |
| Unknown | The view is blocked, lost or ambiguous. | Pause decisions and allow manual review. |

**Available** describes visible readiness for seating. The camera cannot verify wiping or sanitation. If a jacket, bag or shadow prevents a reliable decision, the table goes to review.

### 3. Send one task and verify the outcome

All thresholds are proposed settings for the prototype. After the **15-second grace period**, the system confirms a departure and records the original time the seats became vacant. If dishes remain **60 seconds after departure**, the floor team receives one task in the web view and a Telegram link to it.

- **Priority** goes to tables that would restore a seating option. For example, clear a four-seat table first if only two-seat tables are available. The oldest task comes first when priorities match or visibility is incomplete.
- **Claiming** records who is handling the task. The timer continues.
- **Clearance** requires five consecutive seconds of a visibly clear, vacant table. The recorded time is the start of that stable interval.
- **Escalation** reaches the shift manager once if the task remains unresolved three minutes after opening. The original task stays open.
- **Dismissal** requires a reason, such as personal belongings, a permanent object or a guest returning. The shift report counts corrections separately.
- **Uncertain outcomes** require review. A lost feed pauses automatic actions. If guests sit down before clearance is visible, the system stops reminders and flags the visit for review. Neither event counts as successful clearing.

### 4. Give the manager a shift report

At shift end, the manager receives a Telegram summary of open tasks, repeated delays and tables worth inspecting. The web report links each figure to its table history. A manager can review a timestamped tabletop image, correct a mistaken event and see the totals update.

| Measure | Calculation | Decision it supports |
| --- | --- | --- |
| Mean occupied time | Total duration of complete seating visits divided by their count. Exclude visits cut off by the recording or interrupted by missing footage. | Identify when guests typically finish and tables turn over. |
| Time awaiting clearing | Sum observed vacant minutes with items remaining. Include open cases. Exclude intervals with a blocked view. | Find where uncleared tables accumulate. |
| Time to clear | Median time from departure to verified clearance for tables with items left behind. Show unresolved and unverified counts alongside it. | Check whether floor coverage is keeping up. |
| Seating choices | At each new seating, list all available tables of the chosen size just before the party sat. If at least two qualified, count one opportunity for each and one selection for the chosen table. | Find locations worth inspecting during comparable shifts. |
| Alert quality | Count opened, verified, dismissed and unresolved tasks. Count escalations separately. Show unknown minutes per table. | Identify noisy alerts and unreliable views. |

A selection rate of **1 in 8** means seven parties chose a different table when this one was available. Compare tables with the same number of alternatives. The report shows raw counts and waits for ten opportunities across at least two comparable shifts before highlighting a location. Joined tables and host-assigned seating are excluded.

**Illustrative shift summary**

> **Lunch · Window area**  
> Tables 4 and 6 accounted for 18 of the room’s 25 minutes awaiting clearing. Two tasks were escalated. One remains open at Table 6.  
> **Now** · Check Table 6.  
> **Next lunch** · Assign someone to cover the window area at peak time and compare clearing delays with a similar shift.

These minutes measure observed table conditions. Estimating lost orders would also require evidence of unmet demand.

## Why this belongs in Delever

[Delever's CRM](https://www.delever.uz/en/products/crm) already organizes guest reviews by order and branch. A floor incident adds evidence for the shift manager before a complaint arrives. A future branch view could place reported complaints beside observed clearing delays in the same time window. There is no need to identify guests or infer which guest wrote a review.

Several vendors already offer parts of this workflow. [Bayonic SERVO](https://bayonic.uz/en/servo) advertises occupancy and clearing-delay analysis. [CamReport](https://camreport.ru/) advertises table cleanliness alerts through Telegram. [VideoXray](https://www.xelpmoc.in/videoxray) describes automatic ticket creation and closure.

The proposed advantage is a single record that helps the manager decide whether to **send someone now, adjust floor coverage next shift, or investigate a seating area**. A restaurant that already makes those decisions reliably has little reason to adopt another tool.

## Two-day build and validation

**Day 1 — Observe the room.** One teammate records consenting volunteers at two to four tables with a fixed elevated phone and turns seat and surface observations into timestamped events. The other builds the floor view, task rules and table history from the same event format.

**Day 2 — Test the full workflow.** Connect notifications, review actions and the shift report. Test a separate recording with different seating sequences and lighting. Keep video local, crop review images to tabletops and delete them after review. The demo runs independently of partner footage and Delever systems.

### Acceptance tests

The following are proposed targets for staged footage. No performance results or field savings have been measured.

| Test | What would count as a pass |
| --- | --- |
| 10 departures with items left for over a minute | At least 9 tasks open between 60 and 70 seconds after departure. No duplicates. |
| 10 departures with the table vacant and clear at 60 seconds | At most 1 unnecessary task. A vacancy timer would alert on all 10. |
| Brief absence, blocked camera, interrupted feed and seating before clearance | No false verified clearance. Each ambiguous case remains traceable. |
| Manually timed complete visits and clearances | Median absolute timing error of 10 seconds or less for each measure. Report missed events separately. |
| A reserved table, two overdue tasks and several seating choices | The first task would restore a table size currently unavailable. Opportunity counts match a hand tally. |

**The deciding field test** is a comparison across similar lunch shifts with alerts silent and active. Track time awaiting clearing per 100 completed visits, unnecessary alerts and camera coverage. If staff receive more interruptions without a meaningful drop in clearing delays, the case for deploying live alerts is weak.
