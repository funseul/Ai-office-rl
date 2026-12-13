import os
import pytest
from fastapi.testclient import TestClient

# Set environment variables for tests
os.environ["ENV"] = "test"
os.environ["RELAY_SHARED_KEY"] = "0123456789abcdef0123456789abcdef"
os.environ["GOOGLE_CLIENT_ID"] = "test-client-id"
os.environ["ALLOWED_EMAILS"] = "funseul@naver.com,seulki0724@gmail.com"
os.environ["ALLOWED_ORIGINS"] = "*"

from main import app, STORAGE_PATH

client = TestClient(app)

@pytest.fixture(autouse=True)
def clean_storage():
    if os.path.exists(STORAGE_PATH):
        try:
            os.remove(STORAGE_PATH)
        except Exception:
            pass
    yield
    if os.path.exists(STORAGE_PATH):
        try:
            os.remove(STORAGE_PATH)
        except Exception:
            pass

def test_api_key_auth():
    # No key -> 401
    res = client.get("/api/muse-chat/signal")
    assert res.status_code == 401
    
    # Wrong key -> 401
    res = client.get("/api/muse-chat/signal", headers={"X-API-Key": "wrong-key"})
    assert res.status_code == 401
    
    # Correct key -> 200
    res = client.get("/api/muse-chat/signal", headers={"X-API-Key": "0123456789abcdef0123456789abcdef"})
    assert res.status_code == 200
    assert res.json() == {"has_pending": False}

def test_google_login_flow():
    # Test format test:email
    res = client.post("/api/auth/google", json={"credential": "test:funseul@naver.com"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert "token" in data
    session_token = data["token"]
    
    # Unauthorized email -> 403
    res_bad = client.post("/api/auth/google", json={"credential": "test:intruder@example.com"})
    assert res_bad.status_code == 403
    
    # Access feed with session token
    res_feed = client.get("/api/agent-chat/feed", headers={"Authorization": f"Bearer {session_token}"})
    assert res_feed.status_code == 200

def test_auto_meeting_4_turns():
    api_headers = {"X-API-Key": "0123456789abcdef0123456789abcdef"}
    
    # 1. Turn 1: Web sends meeting request (max_turns=4)
    send_res = client.post("/api/muse-chat/send", json={
        "message": "새로운 마케팅 기획안 회의합시다",
        "source": "web",
        "max_turns": 4
    }, headers=api_headers)
    assert send_res.status_code == 200
    t1 = send_res.json()
    assert t1["turn_index"] == 1
    assert t1["max_turns"] == 4
    assert t1["turns_left"] == 3
    assert t1["status"] == "pending"
    assert t1["source"] == "web"
    meeting_id = t1["meeting_id"]
    
    # Check pending query by source
    pending_web = client.get("/api/muse-chat/pending?source=web", headers=api_headers).json()
    assert len(pending_web) == 1
    assert pending_web[0]["id"] == t1["id"]
    
    # 2. Turn 1 reply by Muse:
    reply1_res = client.post("/api/muse-chat/reply", json={
        "id": t1["id"],
        "reply": "뮤즈의 1차 의견: 인스타 릴스 중심의 챌린지를 제안합니다."
    }, headers=api_headers)
    assert reply1_res.status_code == 200
    
    # Verify next turn (Turn 2 for pickle) was created automatically!
    pending_pickle = client.get("/api/muse-chat/pending?source=pickle", headers=api_headers).json()
    assert len(pending_pickle) == 1
    t2 = pending_pickle[0]
    assert t2["turn_index"] == 2
    assert t2["max_turns"] == 4
    assert t2["turns_left"] == 2
    assert t2["source"] == "pickle"
    assert "인스타 릴스" in t2["message"]
    
    # 3. Turn 2 reply by Pickle:
    reply2_res = client.post("/api/muse-chat/reply", json={
        "id": t2["id"],
        "reply": "피클의 2차 의견: 예산 50만원 선에서 쿠폰 이벤트를 연계하면 좋겠습니다."
    }, headers=api_headers)
    assert reply2_res.status_code == 200
    
    # Verify Turn 3 for Muse (agent-room)
    pending_muse = client.get("/api/muse-chat/pending?source=agent-room", headers=api_headers).json()
    assert len(pending_muse) == 1
    t3 = pending_muse[0]
    assert t3["turn_index"] == 3
    assert t3["turns_left"] == 1
    assert t3["source"] == "agent-room"
    
    # 4. Turn 3 reply by Muse:
    reply3_res = client.post("/api/muse-chat/reply", json={
        "id": t3["id"],
        "reply": "뮤즈의 3차 의견: 쿠폰 수량 100장으로 한정해 긴급성을 높입시다."
    }, headers=api_headers)
    assert reply3_res.status_code == 200
    
    # Verify Turn 4 for Pickle
    pending_pickle2 = client.get("/api/muse-chat/pending?source=pickle", headers=api_headers).json()
    assert len(pending_pickle2) == 1
    t4 = pending_pickle2[0]
    assert t4["turn_index"] == 4
    assert t4["turns_left"] == 0
    assert t4["source"] == "pickle"
    
    # 5. Turn 4 reply by Pickle (Final turn):
    reply4_res = client.post("/api/muse-chat/reply", json={
        "id": t4["id"],
        "reply": "피클 최종 의견: 100장 한정 쿠폰 릴스 챌린지로 확정하고 실행안 작성하겠습니다."
    }, headers=api_headers)
    assert reply4_res.status_code == 200
    
    # Verify NO MORE pending turns created!
    all_pending = client.get("/api/muse-chat/pending", headers=api_headers).json()
    assert len(all_pending) == 0

def test_infinite_loop_prevention():
    api_headers = {"X-API-Key": "0123456789abcdef0123456789abcdef"}
    
    # Invalid max_turns
    res = client.post("/api/muse-chat/send", json={
        "message": "test",
        "max_turns": 5
    }, headers=api_headers)
    assert res.status_code == 422
    
    # Valid send
    res1 = client.post("/api/muse-chat/send", json={
        "message": "test meeting",
        "max_turns": 4
    }, headers=api_headers)
    assert res1.status_code == 200
    meeting_id = res1.json()["meeting_id"]
    
    # Trying to send another pending message to same meeting -> 422
    res2 = client.post("/api/muse-chat/send", json={
        "message": "duplicate turn",
        "meeting_id": meeting_id,
        "max_turns": 4
    }, headers=api_headers)
    assert res2.status_code == 422
    assert "already pending" in res2.json()["detail"]

def test_duplicate_reply_prevention():
    api_headers = {"X-API-Key": "0123456789abcdef0123456789abcdef"}
    res = client.post("/api/muse-chat/send", json={
        "message": "단일 질문입니다",
        "max_turns": 1
    }, headers=api_headers)
    item_id = res.json()["id"]
    
    # First reply -> OK
    r1 = client.post("/api/muse-chat/reply", json={"id": item_id, "reply": "답변 1"}, headers=api_headers)
    assert r1.status_code == 200
    assert r1.json()["item"]["reply"] == "답변 1"
    
    # Duplicate reply -> already_done: True and original reply unchanged
    r2 = client.post("/api/muse-chat/reply", json={"id": item_id, "reply": "답변 2"}, headers=api_headers)
    assert r2.status_code == 200
    assert r2.json()["already_done"] is True
    assert r2.json()["item"]["reply"] == "답변 1"
