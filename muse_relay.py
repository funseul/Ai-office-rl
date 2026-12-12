import os
import json
import time
import requests

RELAY_URL = os.environ.get("RELAY_URL", "https://ai-office-relay.onrender.com")
RELAY_SHARED_KEY = os.environ.get("RELAY_SHARED_KEY", "")

def run_muse_agent():
    if not RELAY_SHARED_KEY:
        print("RELAY_SHARED_KEY is not set.")
        return
        
    headers = {"X-API-Key": RELAY_SHARED_KEY}
    
    # 1. Check signal
    try:
        sig_res = requests.get(f"{RELAY_URL}/api/muse-chat/signal", headers=headers, timeout=10)
        if sig_res.status_code != 200:
            print(f"Signal check failed: {sig_res.status_code}")
            return
        if not sig_res.json().get("has_pending"):
            print("No pending messages.")
            return
    except Exception as e:
        print(f"Error checking signal: {e}")
        return
        
    # 2. Get pending for muse (source: web or agent-room)
    try:
        res = requests.get(f"{RELAY_URL}/api/muse-chat/pending", headers=headers, timeout=10)
        pending = res.json()
        muse_items = [m for m in pending if m.get("source") in ("web", "agent-room")]
        if not muse_items:
            print("No pending messages for Muse.")
            return
            
        for item in muse_items:
            print(f"Processing turn {item.get('turn_index')}/{item.get('max_turns')} (ID: {item.get('id')})")
            print(f"Prompt:\n{item.get('message')}\n")
            
            # Example reply generation or webhook
            reply_text = f"뮤즈 응답: 회의 주제에 대해 기획 및 아이디어를 정리했습니다. (턴 {item.get('turn_index')})"
            
            # Post reply
            reply_res = requests.post(
                f"{RELAY_URL}/api/muse-chat/reply",
                headers=headers,
                json={"id": item["id"], "reply": reply_text},
                timeout=10
            )
            print("Reply result:", reply_res.json())
    except Exception as e:
        print(f"Error handling pending messages: {e}")

if __name__ == "__main__":
    run_muse_agent()
