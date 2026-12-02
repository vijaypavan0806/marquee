"""Marquee - zero-dependency server (Python 3.9+ stdlib, SQLite). Data lives in ../data, never in source_code."""
import base64, hashlib, hmac, json, mimetypes, os, re, secrets, sqlite3, time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
DATA, UP, STATIC = ROOT / "data", ROOT / "data" / "uploads", Path(__file__).resolve().parent / "static"
DB_PATH = DATA / "database" / "marquee.db"
for d in (UP, DB_PATH.parent, DATA / "backups"): d.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = 15 * 1024 * 1024
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, pw TEXT, role TEXT, tutor_id INTEGER,
  active INTEGER DEFAULT 1, leetcode TEXT DEFAULT '', profile TEXT DEFAULT '{}', resume_file INTEGER);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER, exp REAL);
CREATE TABLE IF NOT EXISTS topics(id INTEGER PRIMARY KEY, day TEXT, kind TEXT, title TEXT, time TEXT, link TEXT);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, title TEXT, type TEXT, descr TEXT, link TEXT, deadline TEXT, created_by INTEGER);
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, task_id INTEGER, student_id INTEGER, status TEXT DEFAULT 'Assigned',
  runtime REAL, memory REAL, answer TEXT DEFAULT '', tutor_comment TEXT DEFAULT '', ai_comment TEXT DEFAULT '', updated TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, user_id INTEGER, scope TEXT DEFAULT 'own', title TEXT, start TEXT, cat TEXT);
CREATE TABLE IF NOT EXISTS notebooks(id INTEGER PRIMARY KEY, user_id INTEGER, category TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY, notebook_id INTEGER, title TEXT, kind TEXT DEFAULT 'text', body TEXT DEFAULT '', file_id INTEGER);
CREATE TABLE IF NOT EXISTS msgs(id INTEGER PRIMARY KEY, conv TEXT, sender INTEGER, body TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS courses(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, owner INTEGER, name TEXT, path TEXT, course_id INTEGER, kind TEXT, ts REAL);
"""
def db():
    c = sqlite3.connect(DB_PATH, timeout=10); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); return c

def hash_pw(p):
    salt = secrets.token_bytes(16)
    return "scrypt$%s$%s" % (salt.hex(), hashlib.scrypt(p.encode(), salt=salt, n=2**14, r=8, p=1).hex())
def check_pw(p, stored):
    try:
        _, s, h = stored.split("$")
        return hmac.compare_digest(hashlib.scrypt(p.encode(), salt=bytes.fromhex(s), n=2**14, r=8, p=1).hex(), h)
    except Exception: return False

def seed():
    c = db(); c.executescript(SCHEMA)
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        lines = ["Marquee initial credentials - change passwords after first login, then delete this file.", ""]
        people = [("Vijay Pavan", "vijaypavan@marquee.com", "admin")] + [(n, e, "student") for n, e in [
            ("Meenakshi", "meenakshi@marquee.com"), ("Chiru Charani Sri", "chiru@marquee.com"), ("Mukhesh", "mukhesh@marquee.com"),
            ("Karthikeya", "karthikeya@marquee.com"), ("Mohana", "mohana@marquee.com"), ("Poojitha", "poojitha@marquee.com"),
            ("Srivalli", "srivalli@marquee.com")]]
        for n, e, r in people:
            pw = secrets.token_urlsafe(9)
            c.execute("INSERT INTO users(name,email,pw,role,tutor_id) VALUES(?,?,?,?,?)", (n, e, hash_pw(pw), r, 1 if r == "student" else None))
            lines.append(f"{e}  {pw}")
        for cat in ("Java", "DSA", "Core Subjects"): c.execute("INSERT OR IGNORE INTO courses(name) VALUES(?)", (cat,))
        (DATA / "initial_credentials.txt").write_text("\n".join(lines) + "\n")
        print("First run: credentials written to data/initial_credentials.txt")
    c.commit(); c.close()

class Err(Exception):
    def __init__(s, code, msg): s.code, s.msg = code, msg

def rows(c, q, a=()): return [dict(r) for r in c.execute(q, a).fetchall()]
def is_tutor(u): return u["role"] in ("admin", "tutor")
def my_students(c, u):
    return rows(c, "SELECT id,name,email,active,leetcode FROM users WHERE role='student'" + ("" if u["role"] == "admin" else " AND tutor_id=%d" % u["id"]) + " ORDER BY name")
def can_see_student(c, u, sid):
    if u["id"] == sid: return True
    return is_tutor(u) and any(s["id"] == sid for s in my_students(c, u))
def clean(s, n=5000): return (s or "").strip()[:n] if isinstance(s, str) or s is None else str(s)[:n]

class H(BaseHTTPRequestHandler):
    server_version = "Marquee"
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json", extra=None):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def user(self, c):
        m = re.search(r"mq=([\w-]+)", self.headers.get("Cookie", ""))
        if not m: return None
        r = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.exp>? AND u.active=1", (m[1], time.time())).fetchone()
        return dict(r) if r else None
    def do_GET(self): self.handle_any("GET")
    def do_POST(self): self.handle_any("POST")
    def do_PUT(self): self.handle_any("PUT")
    def do_DELETE(self): self.handle_any("DELETE")
    def handle_any(self, method):
        u = urlparse(self.path); path, q = u.path, parse_qs(u.query)
        if not path.startswith("/api/"):
            f = (STATIC / ("index.html" if path in ("/", "") else path.lstrip("/"))).resolve()
            if f.is_file() and STATIC.resolve() in f.parents:
                return self.send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            return self.send(404, b"Not found", "text/plain")
        c = db()
        try:
            body, n = {}, int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD * 1.5: raise Err(413, "Too large")
            if n: body = json.loads(self.rfile.read(n) or b"{}")
            if path == "/api/login" and method == "POST": return self.login(c, body)
            me = self.user(c)
            if not me: raise Err(401, "Not logged in")
            if method != "GET" and self.headers.get("X-Requested-With") != "marquee": raise Err(403, "Bad request origin")
            res = self.route(c, me, method, path, q, body)
            c.commit()
            if isinstance(res, tuple): return self.send(200, res[0], res[1], res[2])
            return self.send(200, res if res is not None else {"ok": True})
        except Err as e: self.send(e.code, {"error": e.msg})
        except Exception as e:
            print("ERR", path, repr(e)); self.send(500, {"error": "Server error"})
        finally: c.close()

    def login(self, c, b):
        r = c.execute("SELECT * FROM users WHERE email=? AND active=1", (clean(b.get("email"), 200).lower(),)).fetchone()
        if not r or not check_pw(b.get("password") or "", r["pw"]):
            time.sleep(0.6); raise Err(401, "Wrong email or password")
        t = secrets.token_urlsafe(32)
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (t, r["id"], time.time() + 14 * 86400)); c.commit()
        self.send(200, {"ok": True}, extra={"Set-Cookie": f"mq={t}; HttpOnly; SameSite=Lax; Path=/; Max-Age={14*86400}"})

    def route(self, c, me, m, path, q, b):
        p = path[5:].split("/"); r0 = p[0]
        tut = is_tutor(me)
        def need_tutor():
            if not tut: raise Err(403, "Tutors only")
        if r0 == "me": return {k: me[k] for k in ("id", "name", "email", "role")}
        if r0 == "logout":
            c.execute("DELETE FROM sessions WHERE user_id=?", (me["id"],)); return
        if r0 == "password":
            if not check_pw(b.get("old") or "", me["pw"]): raise Err(400, "Current password is wrong")
            if len(b.get("new") or "") < 8: raise Err(400, "Use at least 8 characters")
            c.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(b["new"]), me["id"])); return
        if r0 == "students":
            need_tutor()
            if m == "GET" and len(p) == 1: return my_students(c, me)
            if m == "POST" and len(p) == 1:
                name, email = clean(b.get("name"), 100), clean(b.get("email"), 200).lower()
                if not name or not re.match(r"^[^@\s]+@[^@\s]+$", email): raise Err(400, "Name and valid email required")
                pw = b.get("password") or secrets.token_urlsafe(9)
                try: c.execute("INSERT INTO users(name,email,pw,role,tutor_id) VALUES(?,?,?,?,?)", (name, email, hash_pw(pw), "student", me["id"]))
                except sqlite3.IntegrityError: raise Err(400, "Email already exists")
                return {"ok": True, "password": pw}
            sid = int(p[1])
            if not can_see_student(c, me, sid): raise Err(403, "Not your student")
            if len(p) == 3 and p[2] == "reset":
                pw = secrets.token_urlsafe(9); c.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(pw), sid)); return {"password": pw}
            if len(p) == 3 and p[2] == "active":
                c.execute("UPDATE users SET active=? WHERE id=?", (1 if b.get("active") else 0, sid)); return
            if m == "PUT":
                c.execute("UPDATE users SET name=?, email=? WHERE id=?", (clean(b.get("name"), 100), clean(b.get("email"), 200).lower(), sid)); return
            return self.profile(c, sid)
        if r0 == "profile":
            if m == "GET": return self.profile(c, me["id"])
            pr = b.get("profile", {})
            prof = {k: clean(pr.get(k, ""), 4000) for k in ("langs", "dsa", "core", "tech", "other")}
            prof["projects"] = [{k: clean(x.get(k, ""), 3000) for k in ("title", "github", "info")} for x in pr.get("projects", [])[:20]]
            c.execute("UPDATE users SET leetcode=?, profile=? WHERE id=?", (clean(b.get("leetcode"), 60), json.dumps(prof), me["id"])); return
        if r0 == "topics":
            if m == "GET": return rows(c, "SELECT * FROM topics WHERE day=? ORDER BY time", (q.get("day", [date.today().isoformat()])[0],))
            need_tutor()
            if m == "POST":
                c.execute("INSERT INTO topics(day,kind,title,time,link) VALUES(?,?,?,?,?)", (clean(b.get("day"), 10) or date.today().isoformat(),
                    "task" if b.get("kind") == "task" else "topic", clean(b.get("title"), 300), clean(b.get("time"), 20), clean(b.get("link"), 500))); return
            c.execute("DELETE FROM topics WHERE id=?", (int(p[1]),)); return
        if r0 == "tasks": return self.tasks(c, me, m, p, b, tut)
        if r0 == "events":
            if m == "GET": return rows(c, "SELECT * FROM events WHERE user_id=? OR scope='all' ORDER BY start", (me["id"],))
            if m == "POST":
                cat = b.get("cat") if b.get("cat") in ("Task", "Topic to Learn", "Meeting", "Personal Task") else "Personal Task"
                c.execute("INSERT INTO events(user_id,scope,title,start,cat) VALUES(?,?,?,?,?)", (me["id"], "all" if tut and b.get("all") else "own",
                    clean(b.get("title"), 200), clean(b.get("start"), 25), cat)); return
            e = c.execute("SELECT * FROM events WHERE id=?", (int(p[1]),)).fetchone()
            if not e or e["user_id"] != me["id"]: raise Err(403, "You can only delete your own events")
            c.execute("DELETE FROM events WHERE id=?", (e["id"],)); return
        if r0 == "notes": return self.notes(c, me, m, p, b)
        if r0 == "chat": return self.chat(c, me, m, p, q, b, tut)
        if r0 == "courses":
            if m == "GET":
                return {"courses": rows(c, "SELECT * FROM courses ORDER BY name"), "files": rows(c,
                    "SELECT f.id,f.name,f.course_id,f.ts,u.name uploader,f.owner FROM files f JOIN users u ON u.id=f.owner WHERE f.kind='material' ORDER BY f.ts DESC")}
            need_tutor()
            try: c.execute("INSERT INTO courses(name) VALUES(?)", (clean(b.get("name"), 100),))
            except sqlite3.IntegrityError: raise Err(400, "Course exists")
            return
        if r0 == "upload" and m == "POST":
            name = re.sub(r"[^\w.\- ]", "_", clean(b.get("name"), 120)) or "file.pdf"
            try: raw = base64.b64decode(b.get("data") or "")
            except Exception: raise Err(400, "Bad file")
            if not raw.startswith(b"%PDF") or len(raw) > MAX_UPLOAD: raise Err(400, "Only PDF files up to 15 MB")
            kind = b.get("kind") if b.get("kind") in ("material", "resume", "note") else "material"
            path = secrets.token_hex(16) + ".pdf"; (UP / path).write_bytes(raw)
            cur = c.execute("INSERT INTO files(owner,name,path,course_id,kind,ts) VALUES(?,?,?,?,?,?)", (me["id"], name, path, b.get("course_id"), kind, time.time()))
            if kind == "resume": c.execute("UPDATE users SET resume_file=? WHERE id=?", (cur.lastrowid, me["id"]))
            return {"id": cur.lastrowid}
        if r0 == "files":
            f = c.execute("SELECT * FROM files WHERE id=?", (int(p[1]),)).fetchone()
            if not f: raise Err(404, "No such file")
            if m == "DELETE":
                if f["owner"] != me["id"] and not tut: raise Err(403, "Not allowed")
                c.execute("DELETE FROM files WHERE id=?", (f["id"],)); (UP / f["path"]).unlink(missing_ok=True); return
            if f["kind"] != "material" and not can_see_student(c, me, f["owner"]): raise Err(403, "Private file")
            return ((UP / f["path"]).read_bytes(), "application/pdf", {"Content-Disposition": 'inline; filename="%s"' % f["name"].replace('"', "")})
        if r0 == "overview":
            need_tutor()
            ids = [s["id"] for s in my_students(c, me)] or [0]; qm = ",".join("?" * len(ids))
            return {"students": len(ids), "pending": rows(c, f"SELECT COUNT(*) n FROM assignments WHERE status='Review Requested' AND student_id IN ({qm})", ids)[0]["n"],
                    "overdue": rows(c, f"SELECT COUNT(*) n FROM assignments a JOIN tasks t ON t.id=a.task_id WHERE a.status!='Completed' AND t.deadline<? AND a.student_id IN ({qm})", [date.today().isoformat(), *ids])[0]["n"]}
        raise Err(404, "Unknown endpoint")

    def profile(self, c, sid):
        r = dict(c.execute("SELECT id,name,email,leetcode,profile,resume_file FROM users WHERE id=?", (sid,)).fetchone())
        r["profile"] = json.loads(r["profile"] or "{}"); return r

    def tasks(self, c, me, m, p, b, tut):
        base = "SELECT a.*, t.title, t.type, t.descr, t.link, t.deadline, u.name student FROM assignments a JOIN tasks t ON t.id=a.task_id JOIN users u ON u.id=a.student_id "
        today = date.today().isoformat()
        def decorate(rs):
            for r in rs: r["overdue"] = r["status"] != "Completed" and (r["deadline"] or "9999") < today
            return rs
        if m == "GET":
            if tut:
                ids = [s["id"] for s in my_students(c, me)] or [0]
                return decorate(rows(c, base + "WHERE a.student_id IN (%s) ORDER BY t.deadline" % ",".join("?" * len(ids)), ids))
            return decorate(rows(c, base + "WHERE a.student_id=? ORDER BY t.deadline", (me["id"],)))
        if m == "POST" and len(p) == 1:
            title, dl = clean(b.get("title"), 300), clean(b.get("deadline"), 10)
            if not title or not dl: raise Err(400, "Title and deadline are required")
            typ = b.get("type") if b.get("type") in ("LeetCode", "Non-LeetCode Problem", "Other") else "Other"
            if tut:
                allowed = {s["id"] for s in my_students(c, me)}
                targets = [i for i in b.get("students", []) if i in allowed]
            else: targets = [me["id"]]
            if not targets: raise Err(400, "Choose at least one student")
            cur = c.execute("INSERT INTO tasks(title,type,descr,link,deadline,created_by) VALUES(?,?,?,?,?,?)", (title, typ, clean(b.get("descr")), clean(b.get("link"), 500), dl, me["id"]))
            for s in targets: c.execute("INSERT INTO assignments(task_id,student_id,updated) VALUES(?,?,?)", (cur.lastrowid, s, today))
            return
        a = c.execute("SELECT * FROM assignments WHERE id=?", (int(p[1]),)).fetchone()
        if not a or not can_see_student(c, me, a["student_id"]): raise Err(404, "Not found")
        act = p[2]
        if act == "submit" and a["student_id"] == me["id"]:
            def beat(v):
                try: return max(0.0, min(100.0, float(v)))
                except (TypeError, ValueError): return None
            c.execute("UPDATE assignments SET status='Review Requested', runtime=?, memory=?, answer=? WHERE id=?", (beat(b.get("runtime")), beat(b.get("memory")), clean(b.get("answer"), 20000), a["id"])); return
        if act == "start" and a["student_id"] == me["id"] and a["status"] == "Assigned":
            c.execute("UPDATE assignments SET status='In Progress' WHERE id=?", (a["id"],)); return
        if act == "feedback" and tut:
            c.execute("UPDATE assignments SET tutor_comment=?, status=? WHERE id=?", (clean(b.get("comment")), "Completed" if b.get("complete") else "Reviewed", a["id"])); return
        raise Err(403, "Not allowed")

    def notes(self, c, me, m, p, b):
        # Category -> Notebook -> Page. Personal/custom notebooks are private; 'tutor' notebooks are visible to the student's tutor.
        def own_nb(i):
            n = c.execute("SELECT * FROM notebooks WHERE id=? AND user_id=?", (i, me["id"])).fetchone()
            if not n: raise Err(404, "Notebook not found")
            return n
        if m == "GET":
            sid = int(p[1]) if len(p) > 1 else me["id"]
            if sid != me["id"] and not can_see_student(c, me, sid): raise Err(403, "No access")
            cats = "('tutor')" if sid != me["id"] else "('personal','tutor','custom')"
            nbs = rows(c, f"SELECT * FROM notebooks WHERE user_id=? AND category IN {cats} ORDER BY id", (sid,))
            for n in nbs: n["pages"] = rows(c, "SELECT id,title,kind,body,file_id FROM pages WHERE notebook_id=? ORDER BY id", (n["id"],))
            return nbs
        if p[1] == "notebook":
            if m == "POST":
                cat = b.get("category") if b.get("category") in ("personal", "tutor", "custom") else "custom"
                c.execute("INSERT INTO notebooks(user_id,category,name) VALUES(?,?,?)", (me["id"], cat, clean(b.get("name"), 100) or "Untitled")); return
            own_nb(int(p[2])); c.execute("DELETE FROM pages WHERE notebook_id=?", (int(p[2]),)); c.execute("DELETE FROM notebooks WHERE id=?", (int(p[2]),)); return
        if p[1] == "page":
            if m == "POST":
                own_nb(int(b.get("notebook_id") or 0))
                c.execute("INSERT INTO pages(notebook_id,title,kind,body,file_id) VALUES(?,?,?,?,?)", (b["notebook_id"], clean(b.get("title"), 200) or "Untitled", "pdf" if b.get("kind") == "pdf" else "text", clean(b.get("body"), 100000), b.get("file_id"))); return
            pg = c.execute("SELECT p.* FROM pages p JOIN notebooks n ON n.id=p.notebook_id WHERE p.id=? AND n.user_id=?", (int(p[2]), me["id"])).fetchone()
            if not pg: raise Err(404, "Page not found")
            if m == "PUT": c.execute("UPDATE pages SET title=?, body=? WHERE id=?", (clean(b.get("title"), 200), clean(b.get("body"), 100000), pg["id"]))
            else: c.execute("DELETE FROM pages WHERE id=?", (pg["id"],))
            return
        raise Err(404, "Unknown")

    def chat(self, c, me, m, p, q, b, tut):
        if p[1] == "convs":
            if tut: return [{"id": "g", "name": "Group chat"}] + [{"id": "d%d" % s["id"], "name": s["name"]} for s in my_students(c, me)]
            return [{"id": "d%d" % me["id"], "name": "My tutor"}, {"id": "g", "name": "Group chat"}]
        conv = p[1]
        if conv != "g" and (not re.fullmatch(r"d\d+", conv) or not can_see_student(c, me, int(conv[1:]))): raise Err(403, "No access")
        if m == "POST":
            t = clean(b.get("body"), 4000)
            if t: c.execute("INSERT INTO msgs(conv,sender,body,ts) VALUES(?,?,?,?)", (conv, me["id"], t, time.time()))
            return
        return rows(c, "SELECT m.id,m.body,m.ts,m.sender,u.name FROM msgs m JOIN users u ON u.id=m.sender WHERE conv=? AND m.id>? ORDER BY m.id LIMIT 300", (conv, int(q.get("after", ["0"])[0])))


if __name__ == "__main__":
    seed()

    port = int(os.environ.get("PORT", "10000"))

    print(f"Marquee running on http://0.0.0.0:{port}")

    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()

