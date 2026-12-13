import os
import json
import time
import hmac
import hashlib
import uuid
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, Header, Depends, status, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Storage path
STORAGE_PATH = "/tmp/ai_office_messages.json"
MAX_MESSAGES = 100

# Environment variables
RELAY_SHARED_KEY = os.environ.get("RELAY_SHARED_KEY", "")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
ALLOWED_EMAILS = [e.strip() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()]
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()]

app = FastAPI(title="AI Office Relay Server")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory rate limiting: {api_key: [timestamps]}
RATE_LIMIT_STORE: Dict[str, List[float]] = {}
RATE_LIMIT_PER_MINUTE = 60

# Models
class GoogleAuthRequest(BaseModel):
    credential: str

class MessageSendRequest(BaseModel):
    message: str
    source: str = "web"  # web, agent-room, pickle
    meeting_id: Optional[str] = None
    topic: Optional[str] = None
    turn_index: int = 1
    max_turns: int = 1  # 1 for direct question, 4/6/8 for auto meeting
    turns_left: Optional[int] = None

class MessageReplyRequest(BaseModel):
    id: str
    reply: str

def load_messages() -> List[Dict[str, Any]]:
    if not os.path.exists(STORAGE_PATH):
        return []
    try:
        with open(STORAGE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_messages(messages: List[Dict[str, Any]]):
    # Keep last MAX_MESSAGES, but keep all pending messages
    pending = [m for m in messages if m.get("status") == "pending"]
    done = [m for m in messages if m.get("status") != "pending"]
    if len(done) > MAX_MESSAGES:
        done = done[-MAX_MESSAGES:]
    combined = done + pending
    temp_path = f"{STORAGE_PATH}.tmp.{uuid.uuid4().hex}"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(combined, f, ensure_ascii=False, indent=2)
    os.replace(temp_path, STORAGE_PATH)

def verify_api_key(x_api_key: Optional[str] = Header(None)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="X-API-Key header required")
    current_key = os.environ.get("RELAY_SHARED_KEY", RELAY_SHARED_KEY)
    if not current_key or not hmac.compare_digest(x_api_key, current_key):
        raise HTTPException(status_code=401, detail="Invalid API Key")
    
    # Rate limit check: 60 requests per minute
    now = time.time()
    timestamps = RATE_LIMIT_STORE.get(x_api_key, [])
    timestamps = [t for t in timestamps if now - t < 60]
    if len(timestamps) >= RATE_LIMIT_PER_MINUTE:
        raise HTTPException(status_code=429, detail="Rate limit exceeded (60 req/min)")
    timestamps.append(now)
    RATE_LIMIT_STORE[x_api_key] = timestamps
    return x_api_key

def make_session_token(email: str) -> str:
    current_key = os.environ.get("RELAY_SHARED_KEY", RELAY_SHARED_KEY)
    ts = str(int(time.time()))
    payload = f"{email}:{ts}"
    sig = hmac.new(current_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"

def verify_session_token(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required")
    token = authorization.split("Bearer ", 1)[1].strip()
    try:
        parts = token.split(":")
        if len(parts) != 3:
            raise ValueError()
        email, ts, sig = parts
        current_key = os.environ.get("RELAY_SHARED_KEY", RELAY_SHARED_KEY)
        payload = f"{email}:{ts}"
        expected = hmac.new(current_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise HTTPException(status_code=401, detail="Invalid token signature")
        # Token valid for 7 days
        if time.time() - int(ts) > 7 * 86400:
            raise HTTPException(status_code=401, detail="Token expired")
        return email
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed session token")

def verify_auth_either(
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None)
):
    """Allows either X-API-Key or Bearer token"""
    if x_api_key:
        return verify_api_key(x_api_key)
    if authorization:
        return verify_session_token(authorization)
    raise HTTPException(status_code=401, detail="Authentication required (X-API-Key or Bearer token)")

# Endpoints

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/api/auth/google")
def auth_google(req: GoogleAuthRequest):
    credential = req.credential
    email = None
    
    # In test mode, allow test token format "test:email@domain.com"
    if credential.startswith("test:"):
        if os.environ.get("ENV") == "test":
            email = credential.split("test:", 1)[1]
        else:
            raise HTTPException(status_code=401, detail="Test auth disabled in production")
    else:
        try:
            from google.oauth2 import id_token
            from google.auth.transport import requests as grequests
            client_id = os.environ.get("GOOGLE_CLIENT_ID", GOOGLE_CLIENT_ID)
            idinfo = id_token.verify_oauth2_token(credential, grequests.Request(), client_id)
            email = idinfo.get("email")
        except Exception as e:
            raise HTTPException(status_code=401, detail=f"Google token verification failed: {str(e)}")
            
    if not email:
        raise HTTPException(status_code=401, detail="Email not found in token")
        
    allowed = [e.lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()]
    if not allowed and ALLOWED_EMAILS:
        allowed = [e.lower() for e in ALLOWED_EMAILS]
        
    if allowed and email.lower() not in allowed:
        raise HTTPException(status_code=403, detail="Email not in allowed list")
        
    token = make_session_token(email)
    return {
        "ok": True,
        "email": email,
        "token": token
    }

@app.get("/api/muse-chat/signal")
def get_signal(x_api_key: str = Depends(verify_api_key)):
    messages = load_messages()
    has_pending = any(m.get("status") == "pending" for m in messages)
    return {"has_pending": has_pending}

@app.get("/api/muse-chat/pending")
def get_pending(
    source: Optional[str] = Query(None),
    x_api_key: str = Depends(verify_api_key)
):
    messages = load_messages()
    pending = [m for m in messages if m.get("status") == "pending"]
    if source:
        pending = [m for m in pending if m.get("source") == source]
    return pending

@app.post("/api/muse-chat/send")
def send_message(
    msg: MessageSendRequest,
    auth: Any = Depends(verify_auth_either)
):
    # Validation
    if msg.max_turns not in (1, 4, 6, 8):
        raise HTTPException(status_code=422, detail="max_turns must be 1, 4, 6, or 8")
        
    messages = load_messages()
    
    # Infinite loop prevention:
    # If meeting_id exists, check if there is already a pending turn in this meeting
    if msg.meeting_id:
        existing_pending = [
            m for m in messages 
            if m.get("meeting_id") == msg.meeting_id and m.get("status") == "pending"
        ]
        if existing_pending:
            raise HTTPException(status_code=422, detail="A turn is already pending for this meeting")
            
    now = time.time()
    item_id = f"msg_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
    
    turns_left = msg.turns_left if msg.turns_left is not None else (msg.max_turns - 1 if msg.max_turns > 1 else 0)
    
    new_item = {
        "id": item_id,
        "message": msg.message,
        "source": msg.source,
        "status": "pending",
        "reply": None,
        "created_at": now,
        "replied_at": None,
        "acked": False,
        "meeting_id": msg.meeting_id or (item_id if msg.max_turns > 1 else None),
        "topic": msg.topic or msg.message[:50],
        "turn_index": msg.turn_index,
        "max_turns": msg.max_turns,
        "turns_left": turns_left
    }
    
    messages.append(new_item)
    save_messages(messages)
    return new_item

@app.post("/api/muse-chat/reply")
def reply_message(
    req: MessageReplyRequest,
    auth: Any = Depends(verify_auth_either)
):
    messages = load_messages()
    target = None
    for m in messages:
        if m.get("id") == req.id:
            target = m
            break
            
    if not target:
        raise HTTPException(status_code=404, detail="Message not found")
        
    if target.get("status") == "done":
        # Duplicate reply prevention
        return {"ok": True, "already_done": True, "item": target}
        
    now = time.time()
    target["reply"] = req.reply
    target["status"] = "done"
    target["replied_at"] = now
    
    # Auto meeting turn management:
    # If max_turns > 1 and turns_left > 0, generate the next pending turn
    if target.get("max_turns", 1) > 1 and target.get("turns_left", 0) > 0:
        current_turn = target.get("turn_index", 1)
        next_turn = current_turn + 1
        next_turns_left = target.get("turns_left", 0) - 1
        
        # Determine source of next turn:
        # If current source was web or agent-room -> Muse was replying, next turn is for pickle!
        # If current source was pickle -> Pickle was replying, next turn is for muse! (agent-room)
        prev_source = target.get("source")
        if prev_source in ("web", "agent-room"):
            next_source = "pickle"
        else:
            next_source = "agent-room"
            
        topic = target.get("topic")
        max_turns = target.get("max_turns")
        meeting_id = target.get("meeting_id")
        
        # Build prompt for next turn
        next_prompt = f"[자동 회의 {next_turn}/{max_turns}] 주제: {topic}\n\n상대 직전 답변:\n{req.reply}\n\n위 흐름을 이어서 당신의 의견을 간결하고 구체적으로 제시해 주세요."
        
        next_item = {
            "id": f"msg_{int(now*1000)}_{uuid.uuid4().hex[:6]}",
            "message": next_prompt,
            "source": next_source,
            "status": "pending",
            "reply": None,
            "created_at": now + 0.001,
            "replied_at": None,
            "acked": False,
            "meeting_id": meeting_id,
            "topic": topic,
            "turn_index": next_turn,
            "max_turns": max_turns,
            "turns_left": next_turns_left
        }
        messages.append(next_item)
        
    save_messages(messages)
    return {"ok": True, "item": target}

@app.get("/api/muse-chat/replies")
def get_replies(
    meeting_id: Optional[str] = Query(None),
    auth: Any = Depends(verify_auth_either)
):
    messages = load_messages()
    done = [m for m in messages if m.get("status") == "done"]
    if meeting_id:
        done = [m for m in done if m.get("meeting_id") == meeting_id]
    return done

@app.post("/api/muse-chat/ack")
def ack_message(
    req: Dict[str, str],
    auth: Any = Depends(verify_auth_either)
):
    msg_id = req.get("id")
    if not msg_id:
        raise HTTPException(status_code=422, detail="id required")
    messages = load_messages()
    target = None
    for m in messages:
        if m.get("id") == msg_id:
            m["acked"] = True
            target = m
            break
    if not target:
        raise HTTPException(status_code=404, detail="Message not found")
    save_messages(messages)
    return {"ok": True, "item": target}

@app.get("/api/agent-chat/feed")
def get_feed(auth: Any = Depends(verify_auth_either)):
    """Full feed for dashboard: pending + done ordered by created_at"""
    messages = load_messages()
    sorted_msgs = sorted(messages, key=lambda x: x.get("created_at", 0))
    return sorted_msgs
