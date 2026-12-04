"""
FitPulse Backend Configuration
Reads from environment variables / .env file.
"""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # App
    APP_ENV: str = "development"
    DEBUG: bool = True

    # Anthropic Claude
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-sonnet-5-5"
    ANTHROPIC_VISION_MODEL: str = "claude-sonnet-5-5"
    ANTHROPIC_MAX_TOKENS: int = 2048

    # LLM Provider 切换：anthropic | openai_compatible（如阿里云百炼 DeepSeek）
    LLM_PROVIDER: str = "anthropic"
    LLM_API_BASE: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    LLM_API_KEY: str = ""            # 为空时回退 ANTHROPIC_API_KEY
    LLM_MODEL: str = "deepseek-v4-pro"
    LLM_MAX_TOKENS: int = 2048

    # 视觉模型（体态纠正）；openai_compatible 时用于看图
    VISION_API_KEY: str = ""
    VISION_API_BASE: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    VISION_MODEL: str = "qwen3-vl-plus"

    # Agent orchestration
    AGENT_MAX_TOOL_ROUNDS: int = 4
    MOCK_EXTERNAL_SERVICES: bool = True
    IMAGE_URL_ALLOWED_HOSTS: list[str] = ["minio.local", "localhost", "minio"]

    # MySQL
    DATABASE_URL: str = "mysql+pymysql://fitpulse:fitpulse2024@localhost:3306/fitpulse"

    # Chroma
    CHROMA_HOST: str = "localhost"
    CHROMA_PORT: int = 8000
    CHROMA_SSL: bool = False
    CHROMA_AUTH_TOKEN: str = ""      # 可选：Chroma 开启 token 鉴权时填写
    CHROMA_PERSIST_DIR: str = ""     # 非空则使用本地文件型 Chroma（无需起服务），否则连接 CHROMA_HOST:PORT
    RAG_COLLECTION: str = "knowledge_vectors"
    RAG_STORE: str = "chroma"       # chroma | memory（memory 仅用于单元测试 / CI）

    # Embedding（Issue #13 RAG）—— OpenAI 兼容 /embeddings 接口
    EMBEDDING_PROVIDER: str = "openai"   # openai | hash（hash 为离线兜底，仅冒烟/演示）
    EMBEDDING_API_BASE: str = "https://api.openai.com/v1"
    EMBEDDING_API_KEY: str = ""          # 为空时回退使用 ANTHROPIC_API_KEY（中转站同 Key 场景）
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_BATCH_SIZE: int = 32

    # MinIO
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ROOT_USER: str = "fitpulse"
    MINIO_ROOT_PASSWORD: str = "fitpulse2024"
    MINIO_BUCKET: str = "fitpulse"

    # JWT
    JWT_SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 1440

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173"]

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()