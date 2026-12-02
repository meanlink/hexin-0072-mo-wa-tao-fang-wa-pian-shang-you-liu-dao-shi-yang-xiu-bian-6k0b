# 墨瓦 · 陶仿瓦片上釉流道试样修边

福湾陶作课在缩比瓦面上练读两头的模拟釉道曲线。旧记录只留同色结果，不容易分辨流道相接还是接缝断阶，也曾将同色异片的修边样签混用。墨瓦保留瓦片编号、沟号、分端观测、修边记录和复描结果。项目仅使用合成曲线。

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18501/health
docker compose exec -T backend python -m scripts.seed_demo
```

网关 18501、API 19501、数据库 18001。查看 `/openapi.json`。账号为 admin、operator、viewer，密码为账号加 `-hexin-demo`。通过 `POST /auth/login` 取得 JWT。操作员登记流道和修边，管理员独立归验，旁观者查询。

同槽反复描线：近、远两端各自可反复重描，同端新线入账时旧线作历史保留；老师可撤掉错描的一端，另一端照旧。两端齐了才能 `POST /groove-trials/{id}/assess` 交叉配对，逐对用同批标样判分并独立验证端差：

- 全过 → `checked` 待归样；全没过 → `needs_trim` 待修边；有过有不过 → `retrace` 复描。
- 复描（撤线/补描后重判）不推进修订号、不占修边次数；只有 `needs_trim` 经 `/trim` 登记本片修边样签才开启下一修订，最多 5 次修边。
- `POST /groove-trials/{id}/withdraw` 撤线只作废该端当前曲线；曲线一旦变动，未决配对与旧判分立即失效，晚回的旧作业判失败、不能放行。
- 管理员经 `/archive` 独立归样，归样即把逐对判定和所用两条曲线快照封存，封存后曲线不可再改。
- `GET /groove-trials/{id}` 查样可核对曲线全史、逐对判定（含所用曲线 ID）与归样封存快照。

1. 08:10 打开 `/tile-catalog/TILE-J2`，一号槽允许 0.45 mm 的端点差。
2. POST `/tile-catalog/TILE-J2/trials` 开 `channel=1`，向 `/groove-trials/{id}/profiles` 登记近、远扫描各六点；描错可向 `/groove-trials/{id}/withdraw` 撤单端。
3. 两端齐了用 `/assess` 配对送评。sample 展示近端 5.0 mm、远端 6.7 mm，断阶待修（`needs_trim`）。
4. 09:00 在 `/trim` 填本片 `TILE-J2` 与修边样签 `TRIM-2`。`TILE-K7` 对照片的签报无法记入。
5. 复现同槽修订两端。5.0 mm 与 5.14 mm 的组合加入合格型（`checked`）；中途描错直接撤线重描，不占修边次数。
6. 管理员独立通过 `/archive` 归样并封存逐对判定与所用曲线，历次结果可在查样接口核对。

对两段端点差、均值差、斜率和波动构成六维表示，使用 Isomap 两维流形和在嵌入空间的 k 近邻分类。48 条合成参考，模型判定和实际端高差同时成立该对才算通过。服务为 Nginx、FastAPI、worker、PostgreSQL、Redis，领域状态和约束见 SQL 与 `backend/domain`。可在 db、redis 就绪后单独运行 `uvicorn main:app` 和 `python -m core.queue_worker`。环境见 `.env.example`。

测试（无需系统级 PostgreSQL/Redis，嵌入式 PG + fakeredis）：

```sh
pip install -r backend/requirements-dev.txt
cd backend && python -m pytest
```

MIT License。
