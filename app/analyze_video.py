import vertexai
from vertexai.generative_models import GenerativeModel, Part
import requests
import os
import time
import json
from datetime import datetime

# ==========================================
# 🔧 設定エリア (ここを書き換えてください)
# ==========================================
# --- 🔧 設定エリア (ここを書き換えてください) ---
PROJECT_ID = "project-aab06d5f-9112-49bd-b82"       # GCPプロジェクトID
LOCATION = "us-central1"

# LINE設定
LINE_ACCESS_TOKEN = "pEZxNUWq32Yq3yWAlMKV7GU2iAsqFTuJJVUhFedmkXXd0yIuDdNkGMYZLI7hmSu1Isr98O/DAqKrU4zII9lngc4OSHggkh5KD+2GcTF6aH2AT1za2aZdOuQAU4jFY+RosvN3tgAKQGvQrACPcjKN7gdB04t89/1O/w1cDnyilFU=" # Step1で発行したトークン
LINE_USER_ID = "U5e5ec2412ff2953a4fa492dfeb47a41e"                # Step1で確認したUから始まるID

# Frigate設定
FRIGATE_URL = os.getenv("FRIGATE_URL", "http://frigate:5000")
SAVE_PATH = "./latest_clip.mp4"

# 🤖 動作・節約設定
CHECK_INTERVAL = 10      # Frigateを見に行く間隔 (秒)
COOLDOWN_SECONDS = 300   # 一度通知したら、次の5分間は似たイベントを無視 (節約用)
MIN_EVENT_DURATION = 3   # 3秒未満の誤検知っぽいイベントは無視

# ==========================================

# --- 初期化 ---
vertexai.init(project=PROJECT_ID, location=LOCATION)
model = GenerativeModel("gemini-2.5-flash")

# 状態管理用
processed_event_ids = set()
last_notification_time = 0

def send_line(text, urgency):
    """LINEに通知を送る関数"""
    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_ACCESS_TOKEN}"
    }
    
    # 緊急度でアイコンを変える
    if urgency == "high":
        icon = "🚨【緊急】"
    elif urgency == "medium":
        icon = "⚠️【注意】"
    else:
        icon = "ℹ️【報告】"
    
    payload = {
        "to": LINE_USER_ID,
        "messages": [
            {
                "type": "text",
                "text": f"{icon}\n{text}"
            }
        ]
    }

    try:
        r = requests.post(url, headers=headers, json=payload)
        r.raise_for_status()
        print("✅ LINE通知送信成功")
    except Exception as e:
        print(f"❌ LINE送信エラー: {e}")

def analyze_and_notify(event_id, label):
    """動画をダウンロードしてGeminiで解析する関数"""
    clip_url = f"{FRIGATE_URL}/api/events/{event_id}/clip.mp4"
    save_path = f"./{event_id}.mp4"
    
    print(f"📥 動画取得中... ID:{event_id} ({label})")
    
    try:
        # 動画ダウンロード
        r = requests.get(clip_url)
        if r.status_code != 200:
            print(f"❌ 動画ダウンロード失敗: Status {r.status_code}")
            return
        
        # サイズチェック (空ファイル対策)
        if len(r.content) < 300:
            print(f"❌ 動画ファイルが小さすぎます（生成待ちの可能性）{len(r.content)} bytes")
            return
        
        with open(save_path, 'wb') as f:
            f.write(r.content)
            
        # Gemini解析開始
        print("🤖 Geminiに見せています... (解析中)")
        with open(save_path, "rb") as f:
            video_data = f.read()
            
        video_part = Part.from_data(data=video_data, mime_type="video/mp4")

        # --- 📝 ここがAIの脳みそ（プロンプト） ---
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
          - 嘔吐している、または苦しそうにしている
          - トイレ以外の場所で粗相（おしっこ・うんち）をしている
          - 誤飲の可能性がある動き
          - 不審者の侵入や、異常な激しい吠え

        Urgency: Medium
          - トイレシーツの上で正しく排泄している（記録のため）
          - ずっと落ち着きがなく歩き回っている
          - 犬がカメラに向かって何かを訴えている

        Urgency: Low
          - 寝ている、水を飲んでいる、普通の移動
          - おもちゃで遊んでいる
        """
        
        response = model.generate_content([video_part, prompt])
        
        # 結果の整形
        raw_text = response.text.replace("```json", "").replace("```", "").strip()
        data = json.loads(raw_text)
        
        print(f"🧐 判定: {data['urgency']} | 内容: {data['comment']}")
        
        # 通知判定
        if data['urgency'] != "low":
            send_line(data['comment'], data['urgency'])
        else:
            print("🍵 平和なので通知はスキップします")

    except Exception as e:
        print(f"❌ 解析エラー: {e}")
        # print(response.text) # デバッグ時はここを有効化
    finally:
        # お掃除
        if os.path.exists(save_path):
            os.remove(save_path)

# ==========================================
# 🚀 メインループ (24時間監視)
# ==========================================
print("👀 AI番犬システム起動中... (Ctrl+Cで停止)")

while True:
    try:
        # 最新イベントを取得 (in_progress=0:終了済み, has_clip=1:動画あり)
        url = f"{FRIGATE_URL}/api/events?limit=5&has_clip=1&in_progress=0"
        try:
            resp = requests.get(url)
            events = resp.json()
        except Exception as e:
            print(f"⚠️ Frigate接続エラー: {e}")
            time.sleep(CHECK_INTERVAL)
            continue

        current_time = time.time()
        
        for event in events:
            eid = event['id']
            label = event['label'] # person, dog, bark 等
            
            # 既に処理済みならスキップ
            if eid in processed_event_ids:
                continue
            
            # --- 🛡️ フィルタリング（門番）ロジック ---
            
            # 1. ゴミイベント除外 (期間が短すぎるもの)
            duration = event['end_time'] - event['start_time']
            if duration < MIN_EVENT_DURATION:
                processed_event_ids.add(eid)
                continue

            # 2. VIP判定 (人間、または吠え声は優先的に通す)
            is_vip = False
            if label == "person":
                is_vip = True
            elif label == "bark":  # 音声検知 (config.ymlの設定が必要)
                is_vip = True
            
            # 3. クールダウン判定
            is_cooldown = (current_time - last_notification_time) < COOLDOWN_SECONDS

            if is_cooldown and not is_vip:
                # クールダウン中、かつVIPじゃない(ただの犬の移動など)なら無視
                print(f"⏳ スキップ: {label} (クールダウン中 / 前回の通知から5分未満)")
                processed_event_ids.add(eid)
                continue
            
            if is_vip and is_cooldown:
                print(f"🚨 【割り込み】 クールダウン中ですが「{label}」なので解析します！")

            # --- 解析実行 ---
            processed_event_ids.add(eid)
            analyze_and_notify(eid, label)
            
            # VIP以外（犬など）の場合はタイマーを更新してクールダウンを開始
            # 人間の場合は連続侵入の可能性があるのでタイマー更新しない（連続通知させる）
            if not is_vip:
                last_notification_time = current_time 
            
            # 1回のループで1件処理したら、少し休む
            break 
            
    except Exception as e:
        print(f"ループ全体のエラー: {e}")
        
    time.sleep(CHECK_INTERVAL)