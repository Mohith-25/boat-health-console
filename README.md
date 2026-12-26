# Boat Health Console (RSKD Labs FS-3)

A live console for one unmanned boat. It tells a healthy sensor apart from one that is **silent**, **frozen** or sending **old data**, and it runs with the internet off.

Demo video (6:29): [video/boat-health-console-demo.mp4](video/boat-health-console-demo.mp4)

## Run it

```bash
git clone https://github.com/Mohith-25/boat-health-console.git
cd boat-health-console
docker compose up --build
```

Dashboard: http://localhost:8080. API: http://localhost:8000 (docs at `/docs`). After the first build, plain `docker compose up` needs no network. Tested with Docker 29 in Linux on Windows (WSL 2): the first build took 160 s, and with the internet cut off it started in 17 s and kept its stored data. Ports 8080 and 8000 must be free.

Without Docker, use `.\run.cmd` on Windows or `bash run.sh` on macOS/Linux. That needs Python 3.11+, Node 20+ and PostgreSQL 14+, and the dashboard is at http://localhost:5173.

| Login | Password | Can |
|---|---|---|
| `viewer` | `viewer123` | look |
| `operator` | `operator123` | also acknowledge alerts and trigger faults |

The simulator starts by itself with seed 42. Fault buttons are on the Overview and Simulator pages.

## Example API call

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"operator","password":"operator123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s localhost:8000/sensors -H "Authorization: Bearer $TOKEN"
curl -s -X POST localhost:8000/simulator/faults -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"fault":"frozen","sensor":"motion","action":"start"}'
```

## Which clock the screen uses

Age, LIVE/STALE and the charts use **sensor time**, so a value is live only while it is young on the boat's clock. SILENT and NO LINK use **received time**, because a silent sensor sends no timestamps to check.

A steady battery is fine: it drains slowly and reports to 0.1 %, so the same value for 16 s is normal and the limit is 60 s. A motion sensor on a floating hull always jitters, so 10 identical samples (0.5 s) means it is stuck.

## Results

Measured on an Intel i5-1135G7 laptop with 16 GB RAM and Windows 11, running natively, not in Docker. Times are mean (min–max) over 5 trials per sensor.

| Fault | Seconds until alert | Missed | False alerts in 10 min |
|---|---|---|---|
| Sensor silent | GPS 3.04 (2.84–3.22), battery 2.82 (2.26–3.05), motion 1.06 (0.92–1.16) | 0 / 15 | 0 |
| Value frozen | GPS 3.92 (3.56–4.18), battery 58.49 (58.01–60.03), motion 0.66 (0.50–0.76) | 0 / 15 | 0 |
| Burst of old readings | 0.24 (0.10–0.33) after the link returns; link-lost alert 2.22 (2.12–2.28) after the drop | 0 / 5 | 0 |

The false-alert figure is one shared 10-minute run with no faults: 0 alerts of any kind. Raw output is in `results/`; repeat it with `python scripts/measure.py faults --trials 5` and `python scripts/measure.py normal --minutes 10`.

## One decision and what it cost

A sensor is called silent only if another sensor has reported since, which proves the link works. Without that rule a link drop looks like a dead motion sensor. The cost: motion silence takes about 1.1 s to report instead of 1.0 s, and if every sensor dies at once the console calls it a lost link.

## What still fails

- Boat and shore clocks must agree to well under 2 s, or live data looks old.
- After a backend restart, a boat that is out of contact is reported only after 20 s.
- A fault that starts and ends while the database is down leaves no stored alert, though the live screen shows it.
- Login has no rate limit, and changing the schema needs a fresh database.

## Tests and more

```bash
docker compose run --rm backend pytest -q      # 53 tests
docker compose run --rm simulator pytest -q    # 10 tests
cd frontend && npm test                        # 6 tests
```

An AI assistant (Claude) wrote and audited code in this project. It was checked with the tests above, the measurement scripts and a real database outage.

[docs/DETAILS.md](docs/DETAILS.md) has the design, every endpoint and all measurements. [SCALING.md](SCALING.md) answers the scaling questions.
