import json
import os
import shutil
import subprocess
import sys
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, db, llm, memory, metrics, safety, tools, scheduler
from .agents import coach

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COOKIE_NAME = "sbc_session"
app = FastAPI(title="Story Bank Coach")


@app.on_event("startup")
def _start():
    db.init()
    if not os.getenv("DISABLE_SCHEDULER"):
        scheduler.start()


@app.middleware("http")
async def authenticate_api_request(request: Request, call_next):
    path = request.url.path
    protected = path.startswith("/api/") and path != "/api/config" and not path.startswith("/api/auth/")
    token = None
    if protected:
        user = auth.user_from_token(request.cookies.get(COOKIE_NAME))
        if not user:
            return JSONResponse({"detail": "Not authenticated"}, status_code=401)
        request.state.user = user
        token = db.set_user_id(user["id"])
    try:
        return await call_next(request)
    finally:
        if token is not None:
            db.reset_user_id(token)


def get_current_user(request: Request):
    user = getattr(request.state, "user", None)
    token = request.cookies.get(COOKIE_NAME)
    if user is None:
        user = auth.user_from_token(token)
    if user is None:
        detail = "Your session expired, please log in again." if token else "Not authenticated"
        raise HTTPException(status_code=401, detail=detail)
    return user


def _ensure_session(session_id):
    if not db.one("SELECT id FROM sessions WHERE id=?", (session_id,)):
        raise HTTPException(404, "Session not found")


def _delete_user_files(uid):
    base = os.path.dirname(db.path())
    for folder in ("uploads", "exports"):
        target = os.path.abspath(os.path.join(base, folder, str(uid)))
        root = os.path.abspath(os.path.join(base, folder))
        if os.path.commonpath((root, target)) == root and os.path.isdir(target):
            shutil.rmtree(target)


def _set_cookie(response, request, token):
    response.set_cookie(COOKIE_NAME, token, max_age=7 * 24 * 60 * 60, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https", path="/")


class RegisterIn(BaseModel):
    name: str
    email: str
    password: str
    confirm_password: str


class LoginIn(BaseModel):
    email: str
    password: str


class StartIn(BaseModel):
    new: bool = False


class ChatIn(BaseModel):
    session_id: int
    text: str


class FbIn(BaseModel):
    session_id: int
    stage_idx: int
    rating: Optional[int] = None
    tag: Optional[str] = None
    text: Optional[str] = None
    skip: bool = False


class RuleIn(BaseModel):
    rule: Optional[str] = None
    active: Optional[bool] = None


@app.get("/api/config")
def config():
    return {"mock": llm.is_mock(), "model": os.getenv("MODEL_NAME", "claude-sonnet-5-5")}


@app.post("/api/auth/register", status_code=201)
def register(b: RegisterIn, request: Request):
    try:
        session = auth.register(b.name, b.email, b.password, b.confirm_password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    response = JSONResponse({"user": session["user"]}, status_code=201)
    _set_cookie(response, request, session["token"])
    return response


@app.post("/api/auth/login")
def login(b: LoginIn, request: Request):
    try:
        session = auth.login(b.email, b.password)
    except PermissionError as e:
        raise HTTPException(429, str(e))
    except ValueError:
        raise HTTPException(401, "Incorrect email or password.")
    response = JSONResponse({"user": session["user"]})
    _set_cookie(response, request, session["token"])
    return response


@app.post("/api/auth/logout")
def logout(request: Request):
    auth.logout(request.cookies.get(COOKIE_NAME))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax",
                           secure=request.url.scheme == "https")
    return response


@app.get("/api/auth/me")
def me(user=Depends(get_current_user)):
    return {"user": user}


@app.post("/api/session/start", dependencies=[Depends(get_current_user)])
def start(b: StartIn = StartIn()):
    return coach.start_session(new=b.new)


@app.post("/api/chat", dependencies=[Depends(get_current_user)])
def chat(b: ChatIn):
    _ensure_session(b.session_id)
    if not b.text.strip():
        raise HTTPException(400, "Message is empty")
    return coach.handle_message(b.session_id, b.text)


@app.post("/api/feedback", dependencies=[Depends(get_current_user)])
def feedback(b: FbIn):
    _ensure_session(b.session_id)
    try:
        return coach.submit_feedback(b.session_id, b.stage_idx, b.rating, b.tag, b.text, b.skip)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/rules", dependencies=[Depends(get_current_user)])
def get_rules():
    rows = memory.rules(active_only=False)
    for r in rows:
        r["feedback_ids"] = json.loads(r["source_feedback_ids"] or "[]")
    return rows


@app.patch("/api/rules/{rid}", dependencies=[Depends(get_current_user)])
def patch_rule(rid: int, b: RuleIn):
    if not db.one("SELECT id FROM learned_rules WHERE id=?", (rid,)):
        raise HTTPException(404, "Rule not found")
    if b.rule is not None:
        db.ex("UPDATE learned_rules SET rule=?,updated_at=? WHERE id=?", (b.rule.strip()[:200], db.now(), rid))
    if b.active is not None:
        db.ex("UPDATE learned_rules SET active=?,updated_at=? WHERE id=?", (int(b.active), db.now(), rid))
    return {"ok": True}


@app.delete("/api/rules/{rid}", dependencies=[Depends(get_current_user)])
def del_rule(rid: int):
    if not db.one("SELECT id FROM learned_rules WHERE id=?", (rid,)):
        raise HTTPException(404, "Rule not found")
    db.ex("DELETE FROM learned_rules WHERE id=?", (rid,))
    return {"ok": True}


@app.get("/api/stories", dependencies=[Depends(get_current_user)])
def stories():
    rows = db.q("SELECT * FROM stories WHERE retired=0 AND hook IS NOT NULL ORDER BY id")
    for r in rows:
        r["competencies"] = json.loads(r["competencies_json"] or "[]")
        if not r.get("polished") and r.get("raw_text"):
            r["polished"] = coach.polish_story(r["raw_text"], r["competencies"][0] if r["competencies"] else "story")["text"]
            db.ex("UPDATE stories SET polished=? WHERE id=?", (r["polished"], r["id"]))
    covered, gaps = coach.coverage()
    return {"stories": rows, "gaps": gaps, "covered": covered}


@app.post("/api/stories/{sid}/retire", dependencies=[Depends(get_current_user)])
def retire(sid: int):
    if not db.one("SELECT id FROM stories WHERE id=?", (sid,)):
        raise HTTPException(404, "Story not found")
    db.ex("UPDATE stories SET retired=1 WHERE id=?", (sid,))
    return {"ok": True}


@app.get("/api/progress", dependencies=[Depends(get_current_user)])
def progress(source: str = "live"):
    if source == "sim":
        p = os.path.join(ROOT, "simulation", "results.json")
        if not os.path.exists(p):
            return {"sessions": []}
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return metrics.progress()


@app.post("/api/simulate", dependencies=[Depends(get_current_user)])
def simulate():
    r = subprocess.run([sys.executable, "-m", "simulation.run_eval"], cwd=ROOT, capture_output=True,
                       text=True, timeout=180)
    if r.returncode:
        raise HTTPException(500, "Simulation failed: " + r.stderr[-400:])
    with open(os.path.join(ROOT, "simulation", "results.json"), encoding="utf-8") as f:
        return json.load(f)


@app.post("/api/upload-cv", dependencies=[Depends(get_current_user)])
async def upload_cv(file: UploadFile = File(...), user=Depends(get_current_user)):
    d = os.path.join(os.path.dirname(db.path()), "uploads", str(user["id"]))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, os.path.basename(file.filename or "cv.txt"))
    with open(p, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        text = tools.run_tool("read_cv", {"path": p})
    except Exception:
        raise HTTPException(400, "Could not read the uploaded file.") from None
    memory.update_profile(cv_text=text)
    return {"chars": len(text)}


@app.get("/api/audit", dependencies=[Depends(get_current_user)])
def audit():
    return {"log": db.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200")}


@app.post("/api/approve/{aid}", dependencies=[Depends(get_current_user)])
def approve(aid: int):
    try:
        return {"result": safety.approve(aid)}
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/reject/{aid}", dependencies=[Depends(get_current_user)])
def reject(aid: int):
    if not db.one("SELECT id FROM audit_log WHERE id=?", (aid,)):
        raise HTTPException(404, "Audit entry not found")
    safety.reject(aid)
    return {"ok": True}


@app.post("/api/prep", dependencies=[Depends(get_current_user)])
def prep():
    return scheduler.run_prep()


@app.delete("/api/data", dependencies=[Depends(get_current_user)])
def wipe(user=Depends(get_current_user)):
    db.reset_user_data(user["id"])
    _delete_user_files(user["id"])
    return {"ok": True}


@app.delete("/api/account", dependencies=[Depends(get_current_user)])
def delete_account(request: Request, user=Depends(get_current_user)):
    db.delete_account(user["id"])
    _delete_user_files(user["id"])
    auth.logout(request.cookies.get(COOKIE_NAME))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax",
                           secure=request.url.scheme == "https")
    return response


@app.get("/api/export", dependencies=[Depends(get_current_user)])
def export():
    return {t: db.q(f"SELECT * FROM {t}") for t in
            ("user_profile", "sessions", "stages", "stories", "feedback", "learned_rules", "messages", "audit_log", "prep")}


app.mount("/", StaticFiles(directory=os.path.join(ROOT, "frontend"), html=True), name="frontend")
