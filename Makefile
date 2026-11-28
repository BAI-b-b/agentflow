.PHONY: install dev test lint docker-up docker-down clean

# 安装依赖
install:
	python -m pip install -r requirements.txt

# 启动后端开发服务器
dev:
	uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

# 运行测试
test:
	pytest -q

# 代码规范检查（安装 ruff 后可用）
lint:
	ruff check backend tests

# Docker 一键启动（API + Redis）
docker-up:
	docker-compose up -d --build

docker-down:
	docker-compose down

# 清理缓存
clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	rm -rf .pytest_cache
