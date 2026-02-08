import vertexai
from vertexai.generative_models import GenerativeModel, Part
import requests
import os
import time
import json
import paho.mqtt.client as mqtt # ⬅️ 追加: MQTTライブラリ
from datetime import datetime

# ==========================================
# 🔧 設定エリア
# ==========================================
PROJECT_ID = "project-aab06d5f-9112-49bd-b82" 
LOCATION = "us-central1"

# LINE設定 (あなたの設定のまま)
LINE_ACCESS_TOKEN = "pEZxNUWq32Yq3yWAlMKV7GU2iAsqFTuJJVUhFedmkXXd0yIuDdNkGMYZLI7hmSu1Isr98O/DAqKrU4zII9lngc4OSHggkh5KD+2GcTF6aH2AT1za2aZdOuQAU4jFY+RosvN3tgAKQGvQrACPcjKN7gdB04t89/1O/w1cDnyilFU="
LINE_USER_ID = "U5e5ec2412ff2953a4fa492dfeb47a41e"

# Frigate設定
FRIGATE_URL = os.getenv("FRIGATE_URL", "http://frigate:5000")

# ⬇️ 【追加】MQTT設定 (HA連携用)
MQTT_BROKER = "mqtt"    # docker-composeのサービス名
MQTT_PORT = 1883
MQTT_TOPIC = "ai_guard/event" # このトピックにデータを投げます

# 🤖 動作・節約設定
CHECK_INTERVAL = 10
COOLDOWN_SECONDS = 300
MIN_EVENT_DURATION = 3

# ==========================================

# --- 初期化 ---
vertexai.init(project=PROJECT_ID, location=LOCATION)
# 動作確認済みのモデルを使用
model = GenerativeModel("gemini-2.5-flash")

processed_event_ids = set()
last_notification_time = 0

# ⬇️ 【新規】HAにデータを送る関数
def send_to_ha(data):
    """Geminiの分析結果をMQTT経由でHome Assistantに送信"""
    try:
        # MQTTクライアント作成
        client = mqtt.Client(client_id="ai_guard_python", protocol=mqtt.MQTTv311)
        # 接続
        client.connect(MQTT_BROKER, MQTT_PORT, 60)
        
        # データをJSON文字列に変換
        payload = json.dumps(data, ensure_ascii=False)
        
        # 送信 (retain=Trueにすると、HA再起動後も最後のステータスが残る)
        client.publish(MQTT_TOPIC, payload, retain=True)
        client.disconnect()
        print("📡 HAへデータを送信しました")
    except Exception as e:
        print(f"❌ HA送信エラー(MQTT): {e}")

def send_line(text, urgency):
    """LINEに通知を送る関数"""
    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_ACCESS_TOKEN}"
    }
    
    if urgency == "high":
        icon = "🚨【緊急】"
    elif urgency == "medium":
        icon = "⚠️【注意】"
    else:
        icon = "ℹ️【報告】"
    
    payload = {
        "to": LINE_USER_ID,
        "messages": [{"type": "text", "text": f"{icon}\n{text}"}]
    }

    try:
        requests.post(url, headers=headers, json=payload)
    except Exception as e:
        print(f"❌ LINE送信エラー: {e}")

def analyze_and_notify(event_id, label):
    """解析メイン処理"""
    clip_url = f"{FRIGATE_URL}/api/events/{event_id}/clip.mp4"
    save_path = f"./{event_id}.mp4"
    
    print(f"📥 動画取得中... ID:{event_id} ({label})")
    
    try:
        r = requests.get(clip_url)
        if r.status_code != 200 or len(r.content) < 1000:
            print("❌ 動画取得失敗またはファイルサイズ不足")
            return
        
        with open(save_path, 'wb') as f:
            f.write(r.content)
            
        print("🤖 Gemini解析中...")
        with open(save_path, "rb") as f:
            video_data = f.read()
            
        video_part = Part.from_data(data=video_data, mime_type="video/mp4")

        prompt = """
        この映像を見て、ペットの見守りおよびセキュリティ担当として分析してください。
        以下のJSON形式のみで出力してください。Markdownのバッククォートは不要です。

        {
          "subject": "被写体 (例: 犬, 人)",
          "action": "行動の詳細 (例: 排泄している, 嘔吐している, 寝ている)",
          "urgency": "low, medium, or high",
          "comment": "管理者への簡潔な報告メッセージ(日本語)"
        }

        ■判定基準
        Urgency: High
          - 嘔吐、誤飲、粗相、不審者、激しい吠え
        Urgency: Medium
          - トイレでの正しい排泄、落ち着きがない、何かを訴えている
        Urgency: Low
          - 寝ている、水飲み、普通の移動、おもちゃ遊び
        """
        
        response = model.generate_content([video_part, prompt])
        raw_text = response.text.replace("```json", "").replace("```", "").strip()
        data = json.loads(raw_text)
        
        print(f"🧐 判定: {data['urgency']} | {data['comment']}")
        
        # ⬇️ 【追加】解析結果に時刻と画像URLを足してHAに送る
        ha_payload = {
            "urgency": data['urgency'],
            "subject": data['subject'],
            "action": data['action'],
            "comment": data['comment'],
            "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "event_id": event_id
        }
        send_to_ha(ha_payload) # HAへ送信！
        
        # LINE通知 (Low以外)
        if data['urgency'] != "low":
            send_line(data['comment'], data['urgency'])

    except Exception as e:
        print(f"❌ 解析エラー: {e}")
    finally:
        if os.path.exists(save_path):
            os.remove(save_path)

# ==========================================
# 🚀 メインループ
# ==========================================
print("👀 AI番犬システム起動中... (HA連携版)")

while True:
    try:
        url = f"{FRIGATE_URL}/api/events?limit=5&has_clip=1&in_progress=0"
        try:
            resp = requests.get(url)
            events = resp.json()
        except Exception:
            time.sleep(CHECK_INTERVAL)
            continue

        current_time = time.time()
        
        for event in events:
            eid = event['id']
            label = event['label']
            
            if eid in processed_event_ids:
                continue
            
            # 短すぎるイベントは無視
            if (event['end_time'] - event['start_time']) < MIN_EVENT_DURATION:
                processed_event_ids.add(eid)
                continue

            # クールダウンロジック
            is_vip = label in ["person", "bark"]
            is_cooldown = (current_time - last_notification_time) < COOLDOWN_SECONDS

            if is_cooldown and not is_vip:
                processed_event_ids.add(eid)
                continue
            
            # 解析実行
            processed_event_ids.add(eid)
            analyze_and_notify(eid, label)
            
            if not is_vip:
                last_notification_time = current_time 
            break 
            
    except Exception as e:
        print(f"ループエラー: {e}")
        
    time.sleep(CHECK_INTERVAL)