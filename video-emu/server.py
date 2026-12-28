"""임시: 진짜 서버를 메모리 저장소로 켠다."""
import sys
sys.path.insert(0, "server")
import uvicorn
from app.config import Settings
from app.main import create_app
uvicorn.run(create_app(Settings(api_token="synthetic-ui-smoke-only", store="memory")), host="127.0.0.1", port=18745)
