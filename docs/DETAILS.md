# Boat Health Console: details

The short version is in the [README](../README.md).

A live console for one unmanned boat that tells a healthy sensor apart from one that has gone **silent**, **frozen**, or is sending **old data**, and works with the internet off.

## Run it

### Without Docker (one script)

Needs Python 3.11+, Node.js 20+ and PostgreSQL 14+ installed. The PostgreSQL server does not need to be running or configured.

```powershell
.\run.cmd            # Windows (or: powershell -ExecutionPolicy Bypass -File run.ps1)
```
```bash
bash run.sh          # macOS / Linux
```

It starts PostgreSQL, the backend, the simulator and the dashboard, then opens http://localhost:5173.

- **First run:** creates `.venv`, installs the packages and creates a private database in `.local/pgdata` on port 5433, so it never touches a system PostgreSQL. This takes a few minutes.
- **Later runs:** skip all of that and start in about 20 seconds.
- **Stopping:** **Ctrl+C** stops everything and keeps the data. If the window was closed instead, run `.\run.cmd -Stop` (or `bash run.sh --stop`).
- **Logs:** written to `.local/logs/`.
- **Options:**
  - `-NoBrowser` / `NO_BROWSER=1`: don't open the browser
  - `-DbPort 5434` / `DB_PORT=5434`: use another database port
- **Settings:** a `.env` file (see `.env.example`) overrides the defaults. With no `JWT_SECRET`, a random one is created once in `.local/jwt_secret`.

### With Docker

```bash
docker compose up --build
```

- Dashboard: http://localhost:8080 (port 5173 with the scripts)
- API: http://localhost:8000 (interactive docs at http://localhost:8000/docs)

| User | Password | Can |
|---|---|---|
| `viewer` | `viewer123` | look at sensors and alerts |
| `operator` | `operator123` | also acknowledge alerts and inject faults |

On first start the backend creates the tables, the sensor list and both logins. The simulator starts sending at once with seed `42`. Data lives in the `pgdata` volume and survives restarts.

**Secrets.** Copy `.env.example` to `.env` to set your own. With no `JWT_SECRET`, a random one is made each time the backend starts, so nothing guessable signs tokens; the cost is that logins end when the backend restarts. `INGEST_TOKEN` defaults to a demo value, and port 8000 is published, so change it outside a local demo.

**Tested on 26 December 2026** with Docker 29.10 and Compose 5.8 in a small Linux system under WSL 2, from a fresh copy of the project. The first `docker compose up --build` took 160 s and all four services came up. All 53 backend and 10 simulator tests passed inside the containers. With the internet route removed, a stop and `docker compose up` took 17 s and the earlier readings were still in the database.

**Offline.** After the first build, `docker compose up` needs no network. The page loads no fonts, scripts or images from outside: it uses system fonts and a bundled build, and a browser check showed every request going to the console's own host.

## Example API calls

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"operator","password":"operator123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

curl -s localhost:8000/sensors -H "Authorization: Bearer $TOKEN"          # latest value, age, state
curl -s localhost:8000/alerts  -H "Authorization: Bearer $TOKEN"          # open and past alerts
curl -s -X POST localhost:8000/simulator/faults -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"fault":"frozen","sensor":"motion","action":"start"}'
curl -s -X POST localhost:8000/alerts/1/acknowledge -H "Authorization: Bearer $TOKEN"
```

As a viewer, the same acknowledge call returns `403 {"detail":"Your role 'viewer' cannot do this. Required role: operator."}` and the refused attempt is written to the audit log.

| Endpoint | Notes |
|---|---|
| `POST /auth/login` | returns a JWT (12 h) |
| `GET /sensors` | per sensor: value, `age_s` (boat clock), `since_received_s`, `lag_s`, `state`, reason |
| `GET /sensors/{id}/history?seconds=60` | stored readings; `is_late` marks backlog |
| `GET /alerts?status=open\|resolved\|all` | |
| `POST /alerts/{id}/acknowledge` | operator only; 404 unknown, 409 already acknowledged (also under concurrent clicks) |
| `GET /alerts/{id}/acknowledgements`, `GET /audit` | who acknowledged what; audit log (operator) |
| `POST /simulator/faults` | operator only. `fault`: `silent`, `frozen` (need `sensor`), `link_drop` (optional `duration_s`); `action`: `start`/`stop` |
| `WS /live` | send `{"type":"auth","token":"…"}` first (`?token=` also works for CLI tests). Then: a snapshot every 250 ms with new chart points, and alert changes as they happen. Closes with code 4401 on a bad or expired token. |
| `POST /ingest` | used by the simulator only, needs `X-Ingest-Token` |

Bad input gets a 422 with a readable message (this includes numbers too big for the database and null characters), e.g. `Invalid input. readings.0.lat: Input should be less than or equal to 90`, or `ts is 3600.0s in the future (limit 5s)`. Database outages return `503 Database unavailable`, never a stack trace.

## How it works

```
simulator ──HTTP POST /ingest every 100 ms──▶ backend (FastAPI) ──▶ PostgreSQL
   ▲  (GPS 1 Hz, battery 1 Hz, IMU 20 Hz)         │ health engine (in memory)
   └──── POST /faults (internal port 9000) ◀──────┤ alert loop 4 Hz → alerts (DB)
                                                  └─ tick loop 4 Hz ─WS /live─▶ React (nginx)
```

- `simulator/sim/models.py`: deterministic sensor models. Values depend only on seed and sample number, so a run can be repeated. The battery drains and gets a pack swap at 20 %, the GPS moves with ~1.5 m noise, and the IMU always jitters.
- `simulator/sim/boat.py`: schedule, faults, store-and-forward. When the link drops or the server refuses a batch, readings queue on the boat. On restore, live readings go first and the backlog follows in chunks of 250.
- `backend/app/health/engine.py`: the rules. It is pure Python with the time passed in, so tests use a fake clock.
- `backend/app/services/alerts.py`: one open alert per (type, sensor), also enforced by a partial unique index.
- `backend/app/main.py`: two loops. The **alert loop** needs the database. The **tick loop** streams sensor states from memory and never waits on the database, so the screen stays truthful during a DB outage (a red banner says alerts are not being stored).
- `backend/app/live.py`: one bounded queue per dashboard. A stuck browser is disconnected instead of slowing detection.

### Two clocks

Every reading stores `sensor_ts` (when the boat took it) and `received_ts` (when the server got it).

| Screen element | Clock |
|---|---|
| Age, LIVE / STALE, chart x-axis | sensor time. A value is live only while it is young by the boat clock. |
| Since received, SILENT, NO LINK | received time. Silence means nothing is arriving. |
| Arrival lag | received − sensor. Over 2 s means the reading is backlog. |

A reading becomes the "latest" value only if its `sensor_ts` is newer than the current latest. Backlog that arrives after newer live data is stored as history and never replaces it. `(sensor_id, sensor_ts)` is unique, so a replayed backlog cannot create duplicates. Readings stamped more than 5 s in the future are rejected: accepted, one would stay "latest" and hide all real data.

### Rules, and why each limit is where it is

| Sensor | Silent after | Frozen when | Why |
|---|---|---|---|
| GPS 1 Hz | 3 s without a reading | 5 identical fixes over ≥ 4 s | Receiver noise changes the last digits on every fix, even at anchor |
| Battery 1 Hz | 3 s | identical for 60 s | Reported to 0.1 % and draining slowly, so a steady value for 10–16 s is **normal**. 60 s is almost 4× the longest repeat in a simulated 24 h (16 s) |
| IMU 20 Hz | 1 s (20 missed samples) | 10 identical samples (0.5 s) | A hull-mounted accelerometer always jitters, so a steady IMU is **never** normal |

- **Link lost**: nothing from any sensor for 2 s gives one link alert. A single sensor is only called silent if another sensor has delivered something newer than its last reading, which proves the link works. That way a link drop never becomes three silent alerts.
- **After an outage**, every sensor gets its full silence limit again from the moment data resumes. The 20 Hz IMU arrives before the 1 Hz sensors, and without this they could be called silent for an instant.
- **After a backend restart**, a boat that has not made contact within 20 s is reported as link lost.
- **Burst of old readings**: 3 or more readings arriving more than 2 s after they were taken, within 5 s. It clears 5 s after the last late reading.
- **No flapping**: an alert resolves only after its condition has been clear for 2 s. If the condition returns sooner, the same alert continues.
- **The browser double-checks**: nothing reads as live if the feed from the server stops for 1.5 s, or if a value ages past its live limit between two server updates.

## Results

Measured on an Intel Core i5-1135G7 (4 cores / 8 threads, 2.4 GHz), 16 GB RAM, Windows 11. The stack ran **natively** (Python 3.13, PostgreSQL 19), not in Docker. Commands: `python scripts/measure.py faults --trials 5` and `python scripts/measure.py normal --minutes 10`; raw output is in `results/`. Delay is `alert.created_at − fault request time`, both on the server clock; mean (min–max) over 5 trials per sensor.

| Fault | Seconds until alert | Missed | False alerts in 10 min |
|---|---|---|---|
| Sensor silent | GPS 3.04 (2.84–3.22), battery 2.82 (2.26–3.05), motion 1.06 (0.92–1.16) | 0 / 15 | 0 |
| Value frozen | GPS 3.92 (3.56–4.18), battery 58.49 (58.01–60.03), motion 0.66 (0.50–0.76) | 0 / 15 | 0 |
| Burst of old readings | 0.24 (0.10–0.33) after the link returns; link-lost alert 2.22 (2.12–2.28) after the drop | 0 / 5 | 0 |

"False alerts in 10 min" is one shared 10-minute run with no faults (`results/normal-20261222-211912.json`; faults are in `results/faults-20261222-211801.json`): **0 alerts of any kind**. It is not a per-fault figure.

No unrelated alert fired during any of the 35 fault trials.

**Why some delays are under the limit.** The limits count from the sensor's **last real reading**, which comes before the fault request. GPS silence, for example, starts from a reading up to 1 s old. A frozen sensor repeats the value it last sent, and the battery may already have shown that value for several seconds, hence 58 s against a 60 s limit.

**Why IMU silence takes about 1.1 s.** The rule waits for the next GPS or battery reading as proof the link is up.

The normal run and the fault trials ran at the same time on two separate copies of the stack. The two result files from earlier the same day (10:23 and 10:34) are from the build before the last alert fixes.

Other measurements, same machine, taken on that earlier build:
- **CPU and memory under normal load:** backend ~1.0 % CPU and 95 MB; simulator 0.5 % and 59 MB; Postgres 0.2 % and under 290 MB.
- **API median latency:** `/sensors` 6 ms, `/alerts` 7 ms, `/system` 11 ms.
- **WebSocket traffic:** 4 messages/s, 9.6 KB/s per dashboard.
- **Ingest:** about 4,400 readings/s from one client (`scripts/bench_ingest.py`).
- **Storage:** 282 bytes per stored reading including indexes.
- **Database killed for 10 s:**
  - ticks stayed at 4/s and all sensors stayed LIVE
  - `/alerts` returned 503
  - after recovery, the boat's buffered readings were stored with no duplicates
- **Concurrent acknowledgement:** 8 simultaneous requests for one alert gave one 200, seven 409s and one acknowledgement row.

## Tests

```bash
docker compose run --rm backend pytest -q        # 53 tests: API, roles, rules, WebSocket, failures
docker compose run --rm simulator pytest -q      # 10 tests: seed, ranges, rates, faults, backlog
cd frontend && npm test                          # 6 tests: what the screen is allowed to call live
```

Backend tests use in-memory SQLite by default. `TEST_DATABASE_URL=postgresql+psycopg://…` runs the same suite on a **throwaway** Postgres database; all 53 pass there too, including the row lock and the partial unique index.

Coverage:
- every rule on a fake clock, including 10 normal minutes with no alerts and a 3-day battery run that never looks frozen
- viewer refused (403) and audited; forged, expired and subject-less tokens; a correctly signed token claiming operator for a viewer
- SQL injection in login, invalid and future readings, duplicates, out-of-order history via the API
- WebSocket auth, close codes, expiry, disconnect cleanup and slow-client eviction
- database down (503, ingest fails fast while the live view keeps updating)

## One decision and what it cost

**Silence needs proof that the link works.** Without it, a link drop shows the IMU as "silent" after 1 s, before the link-lost rule (2 s) fires, so the operator sees the wrong cause. Requiring another sensor to have delivered something newer fixes that, at a cost: IMU silence is reported in ~1.1 s instead of 1.0 s, because the proof arrives with the next 1 Hz GPS reading. And if every sensor dies at once, this console cannot tell that apart from a link failure, and calls it a link failure.

## What still fails / limitations

- **No migrations.** Tables are created with `create_all`, so a schema change needs a fresh volume (`docker compose down -v`).
- **Clocks.** Stale detection assumes boat and shore clocks agree to well under 2 s; more skew than that makes live data look stale, or backlog look live.
- **Faults during a DB outage.** A fault that starts and ends while the database is down produces no stored alert. The live screen still shows it.
- **Security.** Login has no rate limit. Tokens last 12 h with no revocation list, though roles are re-read from the database on each request. `/ingest` uses a shared token.
- **Restarts.** Alerts left open when the backend restarts are closed as "backend restarted" rather than carried over.
- **Throughput.** One ingest process manages about 4,400 readings/s: plenty for one boat (22/s), not for a fleet (see `../SCALING.md`).

## Layout

```
backend/   app/{routes,services,health}, models, auth, schemas; tests/
simulator/ sim/{models,boat,main}.py; tests/
frontend/  React + TypeScript + Vite + Tailwind + Recharts, served by nginx; src/logic.test.ts
scripts/   measure.py, bench_ingest.py
results/   raw measurement output (results/pre-audit: older runs, not the reported numbers)
SCALING.md answers to the five scaling questions
```

## Use of AI tools

The code was written and then audited with an AI assistant (Claude). It was checked by running the test suites, the measurement scripts, a real database outage and the dashboard against PostgreSQL. The audit found and fixed:
- WebSocket refusals that never reached the browser
- a slow browser able to stall alert detection
- future timestamps able to hide all real data
- a double-acknowledge race
- a battery model that went flat and caused false "frozen" alerts after ~3 h
- ticks stopping during a database outage
- a duplicate index
- ~200 ms of wasted setup on every fault request
