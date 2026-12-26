# Scaling questions

Measured on an i5-1135G7 laptop with PostgreSQL 19, running natively:

- current build: 282 bytes per reading with indexes; 4,362 readings/s from one client (`scripts/bench_ingest.py`)
- narrow table with a unique index on `(boat, sensor, sensor_ts)`, loaded with `COPY` in time order: 60 B of table + 48 B of index = 108 bytes per row, and 81,000 rows/s on one connection over 3.26 million rows

## 1. Two hundred boats

200 boats × 50 sensors × 1/s = **10,000 messages/s**, or **864 million rows/day**. At my current 282 B that is 243 GB/day, and one process stores only 4,400 rows/s.

I would change two things:

- **Narrow table.** `boat, sensor, sensor_ts, received_ts, value` instead of JSON: 108 B per row, so **93 GB/day**. Nearly half of that is the unique index, which I keep because it blocks duplicates.
- **COPY into daily partitions.** Buffer one second per boat, then COPY. My 81,000 rows/s test is 8× the load, but a full day's index will not fit in memory, so I would expect less and test it on the real server.

**Retention:** raw readings for 7 days (about 650 GB), dropped a partition at a time. One-minute summaries for a year: 10,000 × 1,440 × 80 B (assumed) ≈ 1.2 GB/day, 420 GB/year.

**Cost:** a crash can lose the buffered second unless boats resend it, each new sensor type needs a mapping to `value`, and after 7 days only one-minute detail is left.

## 2. One screen, 200 boats

**Show** 200 tiles, worst first. Each has the boat name, one state colour, its worst sensor with that reading's age, and the number of unacknowledged alerts. The question stays the same as today: can I trust this boat right now?

**Do not send** raw readings, chart points, or sensor values for healthy boats. With today's design each boat costs 9.6 KB/s per dashboard, so 200 would cost about 1.9 MB/s. State changes plus a summary once a second are about 200 × 60 B = 12 KB/s.

**Redraw** once a second, and at once when a state changes. Ages count up in the browser, as they do now. Opening a boat subscribes to its full 4 Hz stream.

**Cost:** the grid can be up to a second behind on values, an operator must open a boat to see its numbers, and the server has to track which boat each browser has open.

## 3. The alert storm

**Today:** one boat's sensors already merge into one "link lost" alert, but boats are not grouped. 60 boats would mean **60 critical alerts and 60 pop-ups in ten seconds**, and the operator has to work out the cause.

**Redesign:**

- Store which mast each boat uses, and hold new link-lost alerts for 10 s.
- If 5 or more boats on one mast are lost in that window, raise **one incident**: "Mast M3 probably down: 60 boats without link since 12:01:03".
- The 60 boat alerts attach to the incident and send no pop-ups. Each tile still shows NO LINK, so nothing is hidden.
- When the mast recovers, any boat that stays silent gets its own alert, because that is a different problem.

**Cost:** a single lost boat is announced up to 10 s later. Someone also has to keep the boat-to-mast table correct, and a boat that fails by coincidence during a mast failure is hidden in the group until the mast is back.

## 4. Everyone comes back

60 boats × 50 sensors × 7,200 s = **21.6 million readings**. At my current 4,400/s that is 82 minutes, with 10,000/s of live data arriving too.

- **Two queues.** Live readings go first. The simulator already sends live before backlog, and the server already marks anything over 2 s late. Backlog gets its own workers, capped at 20,000 rows/s, so it clears in 18 minutes. Live and backlog together are 30,000/s, against the 81,000/s I measured with COPY.
- **Old never replaces live.** Already built: a reading becomes "latest" only if its sensor time is newer.
- **No duplicates.** Already built: `(sensor, sensor_ts)` is unique and repeats are ignored. With many boats the key becomes `(boat, sensor, sensor_ts)`. COPY cannot skip duplicates, so backlog is copied to a temporary table first, then inserted with `ON CONFLICT DO NOTHING`.
- Boats resend from the last acknowledged chunk, not from the start.

**Cost:** history has gaps for up to 18 minutes, which the screen must say. Backlog is written twice, and the unique index takes 48 B per row.

## 5. Air-gapped for a year

- **Clocks:** a local time server with a GPS receiver, used by the boats too. Alert if any offset passes 0.5 s.
- **Passwords:** kept in a local file, never in the image. A script rotates them every 90 days; old and new signing keys overlap for a day.
- **Patches:** signed image bundles each month on scanned media, tried on a spare machine first.
- **Disk:** old readings are deleted (this build keeps 24 h), Docker logs are capped at 30 MB per service, and an alert fires at 80 % full.
- **Logs out:** a script writes logs and settings, without secrets, to a USB stick.

**Most teams forget the clocks.** A full disk or an expired password stops something, so people notice. A drifting clock breaks nothing visibly. My stale check compares boat time with shore time against a 2 s limit: a few seconds of drift makes live data look old, or old data look live, and the operator stops believing the screen.

**Cost:** a GPS receiver and a spare machine to buy, and a monthly visit by someone trusted to carry the media.
