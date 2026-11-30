"""
GymSync: double-click it and it does everything.

  1. git pull                      (gets what you logged on your other computers)
  2. reads your Notes .md files    (Push.md, Pull.md, Legs.md ... the file name is the split)
  3. adds every session whose date isn't in gym/workouts.json yet
  4. rebuilds dashboard.html       (gym + runs_clean.json)
  5. git commit + git push
  6. opens the dashboard

First launch asks for your Notes folder (and the repo folder if GymSync isn't inside it).
Choices are saved in gymsync_config.json next to the app, one per computer.
You can also drag .md files onto GymSync to import just those.

Developer / headless use:
  python gymsync.py --cli --repo PATH --notes PATH [--no-git] [--redo 28.10.2026]
"""
import json, os, re, subprocess, sys, threading, queue, webbrowser
from datetime import date

NEW_GYM_FROM = "2026-01-01"          # sessions before this date = old gym
OLD_GYM_CABLE_FACTOR = 1.0           # old gym cable kg count 1:1 (lb stacks, already converted)

DB_REL = os.path.join("gym", "workouts.json")
EX_REL = os.path.join("gym", "exercises.json")
RUNS_REL = "runs_clean.json"
DASH_REL = "dashboard.html"
CONFIG_NAME = "gymsync_config.json"


# ============================== parsing ==============================

def norm(s):
    s = s.lower().replace("’", "'")
    s = re.sub(r"[^a-z0-9,\- ]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" ,-")


def load_exercises(repo):
    ex = json.load(open(os.path.join(repo, EX_REL), encoding="utf-8"))
    lookup = {}
    for name, meta in ex.items():
        for a in meta.get("aliases", []) + [name]:
            lookup[norm(a)] = name
    return ex, lookup


def find_exercise(raw, lookup):
    k = norm(raw)
    for cand in (k, k.rstrip("s"), k + "s"):
        if cand in lookup:
            return lookup[cand]
    return None


DATE_RE = re.compile(r"^\s*\*\*\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})")
EX_RE = re.compile(r"^\s*-?\s*\+\+(.+?)\+\+\s*(.*)$")
NUM = r"(\d+(?:[.,]\d+)?)"


def parse_header(line):
    m = DATE_RE.match(line)
    d, mth, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    rest = line[m.end():].replace("*", " ")
    info = {"date": date(y, mth, d).isoformat()}
    bw = re.search(r"BW\s*:?\s*" + NUM, rest, re.I) or re.search(NUM + r"\s*kg(?:\s*BW)?", rest, re.I)
    if bw:
        info["bw"] = float(bw.group(1).replace(",", "."))
        rest = rest.replace(bw.group(0), " ")
    bf = re.search(r"BF\s*:?\s*" + NUM + r"\s*%?", rest, re.I)
    if bf:
        info["bf"] = float(bf.group(1).replace(",", "."))
        rest = rest.replace(bf.group(0), " ")
    tags = [t.strip(" .:()") for t in re.split(r"[,·|()]", rest)]
    tags = [t for t in tags if t and t.lower() != "bw"]
    if tags:
        info["tags"] = tags
    return info


def parse_sets(text, meta, warn):
    """'50kg x10, 55kg x8 + 45kg x4, x10-10 (x3)' -> list of sets."""
    sets, last_w = [], None
    is_bw = meta.get("type") == "bodyweight"
    for chunk in [c.strip(" .") for c in text.split(",")]:
        if not chunk:
            continue
        repeat = 1
        rm = re.search(r"\(\s*x\s*(\d+)\s*\)", chunk)
        if rm:
            repeat = int(rm.group(1))
            chunk = chunk[:rm.start()] + chunk[rm.end():]
        group = []
        for i, part in enumerate(re.split(r"\s\+\s*", chunk.strip())):
            part = part.strip(" .")
            w = None
            wm = re.search(r"(\+?)" + NUM + r"\s*kg", part, re.I)
            if wm:
                w = float(wm.group(2).replace(",", "."))
            elif re.search(r"\bBW\b", part):
                w = 0.0
            rm2 = re.search(r"x\s*(\d+)(?![\d.,]*\s*kg)(?:\s*-\s*(\d+))?", part) or re.fullmatch(r"(\d+)\s*-\s*(\d+)", part.strip())
            if not rm2:
                warn(f"no reps found in '{part}'")
                continue
            a, b = int(rm2.group(1)), rm2.group(2)
            if w is None:
                w = last_w if last_w is not None else (0.0 if is_bw or meta.get("type") == "plate" else None)
                if w is None:
                    warn(f"no weight for '{part}'")
            s = {"w": w, "r": [a, int(b)] if b else a}
            if re.search(r"\bF\b", part):
                s["f"] = True
            if i > 0:
                s["drop"] = True
            else:
                last_w = w
            group.append(s)
        for _ in range(repeat):
            sets.extend(dict(s) for s in group)
    return sets


def parse_file(path, ex_meta, lookup):
    split = re.sub(r"^[0-9a-f]{8}-", "", os.path.splitext(os.path.basename(path))[0])
    sessions, cur, loose = [], None, []
    for ln, line in enumerate(open(path, encoding="utf-8-sig", errors="replace"), 1):
        line = line.rstrip()
        warn = lambda msg: (cur["_warn"] if cur else loose).append(f"{split} line {ln}: {msg}")
        if not line.strip() or line.startswith("#") or line.strip().startswith("!["):
            continue
        if DATE_RE.match(line):
            try:
                cur = {**parse_header(line), "split": split, "exercises": [], "notes": [], "_warn": []}
            except ValueError:
                loose.append(f"{split} line {ln}: impossible date '{line.strip()}'")
                cur = None
                continue
            cur["gym"] = "new" if cur["date"] >= NEW_GYM_FROM else "old"
            sessions.append(cur)
            continue
        if cur is None:
            continue
        m = EX_RE.match(line)
        if m:
            raw_name, rest = m.group(1).strip(" :"), m.group(2)
            notes = re.findall(r"\*([^*]+)\*", re.sub(r"\*\*[^*]*\*\*", "", rest))
            rest = re.sub(r"\*\*[^*]*\*\*", "", rest)
            rest = re.sub(r"\*[^*]*\*", "", rest)
            name = find_exercise(raw_name, lookup)
            if not name:
                warn(f"new exercise '{raw_name}' (imported as-is; add it to gym/exercises.json if it's another name for an existing one)")
                name = raw_name
            e = {"name": name, "raw": line.strip(), "sets": parse_sets(rest, ex_meta.get(name, {}), warn)}
            if notes:
                e["notes"] = [n.strip() for n in notes]
            cur["exercises"].append(e)
        elif re.fullmatch(r"\s*\*[^*].*\*[\s.]*", line):
            cur["notes"].append(line.strip(" *."))
        else:
            warn(f"couldn't read: '{line.strip()}'")
    for s in sessions:
        if not s["notes"]:
            del s["notes"]
    return sessions


def looks_like_workout_file(path):
    try:
        text = open(path, encoding="utf-8-sig", errors="replace").read()
    except OSError:
        return False
    return bool(re.search(r"^\s*\*\*\s*\d{1,2}\.\d{1,2}\.\d{2,4}", text, re.M) and "++" in text)


def import_notes(repo, md_files, redo=(), log=print):
    ex_meta, lookup = load_exercises(repo)
    db_path = os.path.join(repo, DB_REL)
    db = json.load(open(db_path, encoding="utf-8")) if os.path.exists(db_path) else {"sessions": []}
    db["sessions"] = [s for s in db["sessions"] if s["date"] not in redo]
    known = {s["date"] for s in db["sessions"]}
    added, warnings = [], []
    for f in md_files:
        for s in parse_file(f, ex_meta, lookup):
            w = s.pop("_warn")
            if s["date"] in known:
                continue
            db["sessions"].append(s)
            known.add(s["date"])
            added.append(s)
            warnings += w
    db["sessions"].sort(key=lambda s: s["date"])
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with open(db_path, "w", encoding="utf-8") as fh:
        json.dump(db, fh, indent=1, ensure_ascii=False)
    return db, ex_meta, added, warnings


def build_dashboard(repo, db, ex_meta):
    path = os.path.join(repo, DASH_REL)
    html = open(path, encoding="utf-8").read()
    payload = json.dumps({"sessions": db["sessions"], "exercises": ex_meta,
                          "oldGymCableFactor": OLD_GYM_CABLE_FACTOR}, ensure_ascii=False)
    runs = "[]"
    runs_path = os.path.join(repo, RUNS_REL)
    if os.path.exists(runs_path):
        runs = open(runs_path, encoding="utf-8-sig").read().strip()
        json.loads(runs)  # raises if runs_clean.json has a typo
    html = re.sub(r"/\*DATA\*/.*?/\*END\*/", lambda _: f"/*DATA*/const DATA = {payload};/*END*/", html, flags=re.S)
    html = re.sub(r"/\*RUNS\*/.*?/\*ENDRUNS\*/", lambda _: f"/*RUNS*/const RUNS = {runs};/*ENDRUNS*/", html, flags=re.S)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


# ============================== git ==============================

class GitError(Exception):
    pass


def git(repo, *args, check=True):
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # no console window
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env, **kw)
    except FileNotFoundError:
        raise GitError("Git isn't installed on this computer. Install it from https://git-scm.com and run GymSync again.")
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed:\n{(p.stderr or p.stdout).strip()}")
    return p


def identity_args(repo):
    has = git(repo, "config", "user.email", check=False).stdout.strip()
    return [] if has else ["-c", "user.name=GymSync", "-c", "user.email=gymsync@users.noreply.github.com"]


# ============================== the whole sync ==============================

def find_repo(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isdir(os.path.join(d, ".git")) and os.path.exists(os.path.join(d, DASH_REL)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def run_sync(repo, md_files, use_git=True, redo=(), log=print):
    if use_git:
        log("⬇  Pulling latest from GitHub…")
        git(repo, "pull", "--rebase", "--autostash")
    log(f"📄  Reading {len(md_files)} notes file(s)…")
    db, ex_meta, added, warnings = import_notes(repo, md_files, redo=redo, log=log)
    if added:
        log(f"✅  {len(added)} new session(s):")
        for s in added:
            n_sets = sum(len(e["sets"]) for e in s["exercises"])
            log(f"     {s['date']}  {s['split']:<6} {len(s['exercises'])} exercises, {n_sets} sets" + (f", BW {s['bw']}" if "bw" in s else ""))
    else:
        log("✅  No new gym sessions (everything was already in).")
    if warnings:
        log("\n⚠  Check these in your notes:")
        for w in warnings:
            log("     " + w)
    dash = build_dashboard(repo, db, ex_meta)
    log("📊  Dashboard rebuilt.")
    if use_git:
        git(repo, "add", "-A", "--", "gym", DASH_REL, RUNS_REL)
        if git(repo, "diff", "--cached", "--quiet", check=False).returncode == 0:
            log("☁  Nothing to push, GitHub is already up to date.")
        else:
            msg = f"GymSync: {len(added)} new session(s)" + (": " + ", ".join(s["date"] for s in added) if added else " (dashboard/runs refresh)")
            git(repo, *identity_args(repo), "commit", "-m", msg)
            log("⬆  Pushing to GitHub…")
            if git(repo, "push", check=False).returncode != 0:
                git(repo, "pull", "--rebase", "--autostash")
                git(repo, "push")
            log("☁  Pushed.")
    return dash


# ============================== config ==============================

def app_dir():
    return os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))


def load_config():
    p = os.path.join(app_dir(), CONFIG_NAME)
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    with open(os.path.join(app_dir(), CONFIG_NAME), "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=1)


def notes_files(folder):
    out = []
    for name in sorted(os.listdir(folder)):
        p = os.path.join(folder, name)
        if name.lower().endswith(".md") and name.lower() != "readme.md" and os.path.isfile(p) and looks_like_workout_file(p):
            out.append(p)
    return out


# ============================== window ==============================

def gui(dropped):
    # test hooks used by the GitHub build (never needed day to day)
    NO_GIT = os.environ.get("GYMSYNC_NO_GIT") == "1"
    AUTOCLOSE = os.environ.get("GYMSYNC_AUTOCLOSE") == "1"
    NO_BROWSER = os.environ.get("GYMSYNC_NO_BROWSER") == "1"
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    root.title("GymSync")
    root.geometry("680x480")
    root.configure(bg="#f4f7fb")
    cfg = load_config()

    repo = cfg.get("repo") if cfg.get("repo") and os.path.isdir(cfg.get("repo", "")) else find_repo(app_dir())
    if not repo:
        messagebox.showinfo("GymSync", "Pick your Jogging repo folder (the one with dashboard.html in it).")
        repo = filedialog.askdirectory(title="Your Jogging repo folder")
        if not repo or not find_repo(repo):
            messagebox.showerror("GymSync", "That folder isn't the repo (no dashboard.html / .git found).")
            return
        repo = find_repo(repo)
    cfg["repo"] = repo

    labels = {}

    def pick_notes():
        folder = filedialog.askdirectory(title="Folder with your gym notes (Push.md, Pull.md…)")
        if folder:
            cfg["notes"] = folder
            save_config(cfg)
            if "notes" in labels:
                labels["notes"].config(text=f"Notes: {folder}")
        return folder

    if not dropped and not (cfg.get("notes") and os.path.isdir(cfg["notes"])):
        messagebox.showinfo("GymSync", "First time on this computer: pick the folder where your gym notes (.md) are.")
        if not pick_notes():
            root.destroy()
            return
    save_config(cfg)

    head = tk.Frame(root, bg="#f4f7fb"); head.pack(fill="x", padx=16, pady=(14, 4))
    tk.Label(head, text="GymSync", font=("Segoe UI", 16, "bold"), bg="#f4f7fb", fg="#18212f").pack(anchor="w")
    tk.Label(head, text=f"Repo: {repo}", font=("Segoe UI", 9), bg="#f4f7fb", fg="#6b7788").pack(anchor="w")
    notes_lbl = tk.Label(head, text=f"Notes: {cfg.get('notes', '(not set)')}", font=("Segoe UI", 9), bg="#f4f7fb", fg="#6b7788")
    notes_lbl.pack(anchor="w")
    labels["notes"] = notes_lbl

    box = tk.Text(root, font=("Consolas", 10), bg="white", fg="#18212f", relief="flat", padx=10, pady=8, wrap="word")
    box.pack(fill="both", expand=True, padx=16, pady=8)

    bar = tk.Frame(root, bg="#f4f7fb"); bar.pack(fill="x", padx=16, pady=(0, 14))
    q, state = queue.Queue(), {"dash": os.path.join(repo, DASH_REL), "busy": False, "ok": False}

    def open_dash():
        if not NO_BROWSER:
            webbrowser.open("file:///" + state["dash"].replace("\\", "/").lstrip("/"))

    def log(msg):
        q.put(("log", msg))

    def worker(files):
        try:
            state["dash"] = run_sync(repo, files, use_git=not NO_GIT, log=log)
            q.put(("done", True))
        except Exception as e:  # show any problem in the window
            q.put(("log", f"\n❌  {e}"))
            q.put(("done", False))

    def start():
        if state["busy"]:
            return
        if not dropped and not (cfg.get("notes") and os.path.isdir(cfg["notes"])):
            if not pick_notes():
                return
        files = dropped or notes_files(cfg["notes"])
        box.delete("1.0", "end")
        state["busy"] = True
        sync_btn.config(state="disabled")
        threading.Thread(target=worker, args=(files,), daemon=True).start()

    def pump():
        while not q.empty():
            kind, val = q.get()
            if kind == "log":
                box.insert("end", val + "\n"); box.see("end")
            else:
                state["busy"] = False
                state["ok"] = val
                sync_btn.config(state="normal")
                if val:
                    box.insert("end", "\nAll done. Opening the dashboard…\n"); box.see("end")
                    open_dash()
                if AUTOCLOSE:
                    root.after(400, root.destroy)
        root.after(120, pump)

    style = dict(font=("Segoe UI", 10, "bold"), relief="flat", padx=14, pady=6, cursor="hand2")
    sync_btn = tk.Button(bar, text="Sync again", command=start, bg="#18212f", fg="white", activebackground="#2f3b4f", activeforeground="white", **style)
    sync_btn.pack(side="left")
    tk.Button(bar, text="Open dashboard", command=open_dash, bg="white", fg="#18212f", **style).pack(side="left", padx=8)
    tk.Button(bar, text="Change notes folder", command=pick_notes, bg="white", fg="#18212f", **style).pack(side="left")
    tk.Button(bar, text="Close", command=root.destroy, bg="white", fg="#18212f", **style).pack(side="right")

    root.after(120, pump)
    root.after(300, start)
    root.mainloop()
    if AUTOCLOSE:
        sys.exit(0 if state["ok"] else 1)


# ============================== entry ==============================

def cli(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--notes", default=None, help="folder with the .md notes")
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--redo", action="append", default=[], help="DD.MM.YYYY to re-import")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    repo = find_repo(a.repo or app_dir())
    if not repo:
        sys.exit("repo not found (needs .git and dashboard.html)")
    redo = []
    for r in a.redo:
        d, m, y = r.split(".")
        redo.append(date(int(y) if len(y) == 4 else 2000 + int(y), int(m), int(d)).isoformat())
    files = a.files or (notes_files(a.notes) if a.notes else [])
    try:
        run_sync(repo, files, use_git=not a.no_git, redo=redo)
    except GitError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--cli" in args:
        cli(args)
    else:
        gui([a for a in args if a.lower().endswith(".md") and os.path.isfile(a)])
