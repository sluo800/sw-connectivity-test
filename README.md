# 申万官网连通性测试（GitHub Actions）

只测一件事：GitHub Actions 的 runner 能不能够到申万官网。

## 怎么跑

1. 在 GitHub 新建一个仓库（公开或私有都行），把本目录的三个文件推上去：
   - `test_sw_connectivity.py`
   - `.github/workflows/test_sw.yml`
2. 打开仓库的 Actions 页 → 左侧选 `test-sw-connectivity` → 右侧 `Run workflow` → `Run workflow`。
3. 等一两分钟，看日志最后一行 `VERDICT`：
   - `申万官网可达, GitHub Actions 可用`（job 绿）→ 可以用 GitHub Actions 做每日采集。
   - `申万官网不可达, GitHub Actions 被拦`（job 红）→ 走腾讯云 SCF。

## 测了什么

- `trend/`：801010 全量日线（直连 urllib）。
- `current/`：一级 31 家当日清单（直连 urllib）。
- `akshare index_hist_sw`：801010（调同一个 trend/ 接口，走 akshare）。

三项里只要 trend/ 通，就算可达；akshare 只是顺带验证库本身没问题。
