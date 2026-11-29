# For moving the bot to a cloud server later (Railway, Fly.io, a VPS...).
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY bot ./bot
COPY data/companies_seed.yaml ./data/
RUN pip install --no-cache-dir .
ENV TZ=Asia/Singapore DB_PATH=data/bot.db
# Mount a volume at /app/data so the database survives restarts.
VOLUME ["/app/data"]
CMD ["python", "-m", "bot.main"]
