# 一键复跑入口（GNU make）。
# Windows 上装了 make 就能用；没有 make 也能直接跑：python scripts/run_all.py
PYTHON ?= python

.PHONY: help test gen gen-check ac-states screenshot pg16 all clean

help:
	@echo "make test        运行单元测试（AC1/AC2/AC3 逐条用例）"
	@echo "make gen         生成导出物（JSON/CSV/MD/SQL）"
	@echo "make gen-check   校验导出物与字典一致"
	@echo "make ac-states   生成逐条 AC 对照日志"
	@echo "make screenshot  无头浏览器出图并校验 PNG 结构"
	@echo "make pg16        PostgreSQL 16 数据库层验证（需 PG16_URL）"
	@echo "make all         一键复跑全链路（= python scripts/run_all.py）"

test:
	$(PYTHON) -m pytest -v

gen:
	$(PYTHON) scripts/gen_all.py

gen-check:
	$(PYTHON) scripts/gen_all.py --check

ac-states:
	$(PYTHON) scripts/gen_ac_states.py

screenshot:
	$(PYTHON) scripts/render_html.py
	$(PYTHON) scripts/screenshot.py

pg16:
	$(PYTHON) scripts/pg16_verify.py

all:
	$(PYTHON) scripts/run_all.py

clean:
	-rm -rf .pytest_cache
	-find . -name __pycache__ -type d -prune -exec rm -rf {} +
