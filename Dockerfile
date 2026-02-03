# 軽量なPython環境を使う
FROM python:3.9-slim

# 作業ディレクトリを作成
WORKDIR /app

# 必要なライブラリをインストール
# (GCPとRequestsだけでOK)
RUN pip install --no-cache-dir requests google-cloud-aiplatform paho-mqtt

# ソースコードをコンテナ内にコピー
COPY ./app/analyze_video.py .

# ログを即時出力するための設定 (これがないとログが遅れる)
ENV PYTHONUNBUFFERED=1

# 実行コマンド
CMD ["python3", "analyze_video.py"]