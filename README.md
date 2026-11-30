# Training: gym + runs

Open `dashboard.html` to see everything. GymSync keeps it up to date.

## Setup (once per computer)

1. Have this repo cloned (you already do) and Git installed.
2. Download **GymSync.exe** (Windows) or **GymSync-mac.zip** (Mac) from the
   [GymSync release](https://github.com/R4ff67/Jogging/releases/tag/gymsync) and put it in this folder.
3. Double-click it. The first time, it asks for the folder where your gym notes (`Push.md`, `Pull.md`…) are.

## Every time

Double-click **GymSync**. It pulls, reads your notes, adds the new sessions, rebuilds the dashboard,
pushes and opens the dashboard. Nothing else to do.

- Runs: edit `runs_clean.json` as usual, then run GymSync. It pushes the run changes too.
- You can drag a single `.md` onto GymSync to import just that file.
- A "Check these" list in the window means a line in your notes couldn't be read.

## How to write a session (in Notes)

The file name is the split (`Push.md` → Push).

```
**28.10.2026:** BW 88.2, BF 18%, not morning
++Bench press:++ 50kg x10, 55kg x8, x5
++DB shoulder press:++ 14kg x8, x7, x8 + 10kg x5
++Dips:++ x8, +5kg x6
++Rows, single hand:++ 20kg x10-10 (x3)
++Plate raise-press:++ 10kg x22-25, x20-20
++Bicep curls:++ 10kg x10-10, x8-8 F
*felt strong*
```

| You write | Means |
|---|---|
| `**DD.MM.YYYY:**` | new session. BW, BF and tags are optional, on the same line |
| `55kg x8, x5` | second set uses the same weight |
| `(x3)` | three identical sets |
| `+ 45kg x4` | drop set / continuation of the same set |
| `x10-10` | left-right (on Plate raise-press: raises-presses) |
| `F` | to failure |
| `+5kg x6` | weighted bodyweight exercise. Plain `x8` = bodyweight |
| `*...*` | a note |

No ranges (`8-12`). Mixed equipment goes on two lines. Before 2026 = old gym (cable kg count 1:1).
A session is only imported once (by date). To change one that's already in, edit `gym/workouts.json`.
New exercise names get imported as-is. Add them to `aliases` in `gym/exercises.json` if they're
another name for an existing exercise.

## Rules the numbers follow

- **Volume** = weight × reps over all sets including drop sets. Dumbbells and single-arm count ×2.
  Bodyweight exercises use your latest logged bodyweight + added weight.
- **e1RM** = weight × (1 + reps/30), from the best set with ≤15 reps.
- **Working weight** = heaviest weight you did 2+ sets with.
- **% of best**: vs your best session ever. **Peak state** = best 3-session average.
- **Gym ring** in the calendar = that session's average % of best across its lifts.

## Files

`gym/workouts.json` (gym database) · `gym/exercises.json` (name map) · `runs_clean.json` (runs) ·
`dashboard.html` (rebuilt by GymSync) · `gymsync.py` (the app's source; GitHub builds the .exe from it)
