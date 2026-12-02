# 野生动物追踪与研究系统

生态学家、野外考察队员和数据分析师共同追踪野生动物活动轨迹，记录行为观测数据，分析种群迁徙规律后按研究周期汇总报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 物种登记 | `species_register` | 物种档案 | 物种名称、保护等级、分布区域 |
| 追踪设备 | `tracking_device` | 设备档案 | 设备编号、设备类型、佩戴对象 |
| 位置记录 | `location_record` | 位置数据 | 设备编号、经纬度、海拔高度 |
| 行为观测 | `behavior_observe` | 观测记录 | 观测对象、行为类型、起止时间 |
| 栖息地调查 | `habitat_survey` | 调查数据 | 调查区域、植被类型、水源距离 |
| 种群普查 | `population_census` | 普查记录 | 普查区域、目标物种、调查方法 |
| 迁徙路线 | `migration_track` | 迁徙路径 | 追踪个体、起点区域、途经区域 |
| 救护记录 | `rescue_record` | 救护档案 | 救护对象、发现地点、伤病情況 |
| 遗传样本 | `genetic_sample` | 样本档案 | 样本编号、来源个体、样本类型 |
| 巡护记录 | `patrol_record` | 巡护日志 | 巡护路线、巡护人员、发现情况 |
| 影像档案 | `photo_archive` | 影像记录 | 拍摄对象、拍摄地点、影像类型 |
| 研究成果 | `research_output` | 研究产出 | 成果标题、研究主题、作者团队 |
| 威胁评估 | `threat_assessment` | 评估报告 | 评估对象、威胁类别、威胁程度 |
| 装备管理 | `equipment_mgmt` | 装备档案 | 装备名称、装备类型、购入日期 |
| 公众宣教 | `public_education` | 宣教资料 | 资料名称、宣教主题、目标受众 |
| 合作项目 | `cooperation_project` | 项目档案 | 项目名称、合作机构、项目周期 |
| 数据分析 | `data_analysis` | 分析记录 | 分析主题、数据来源、分析方法 |
| 年度总结 | `annual_summary` | 总结报告 | 报告年份、覆盖物种、主要发现 |

## 采样包交接（栖息地调查 → 种群普查）

栖息地调查与种群普查之间新增**可导出、可回填的采样包**工作流，领域服务在
`backend/app/services/sampling_package.py`，工作流路由在
`backend/app/routers/sampling.py`，前端专用页面为
`frontend/src/views/SamplingPackageView.vue`（导航「采样包交接」，路由
`/sampling-package`）。采样包同时注册为第 19 个通用模块 `sampling_package`，
可在通用工作台 `/sampling_package` 列表/详情/动作中使用。

内置场景种子（包号 `SP-20260603-A01`，同一包内 A、B 两条样带）：

- 甲在周三（2026-06-03）按旧有效路线采完样带 A，三个观察点 A-P1=4 只、
  A-P2=6 只（北段，周四边界更正后仍在本期边界内）、A-P3=3 只（南段，
  周四 2026-06-04 边界更正 `BC-20260604-A` 认定落在本期范围之外），
  三处现场签收凭据 `QS-A-20260603-01/02/03` 均已确认且未撤销，原始观察保留。
- 周四下发复查限制 `RC-20260604-A-S`：**周四后再进 A 南段须先复查**，
  限制只针对当前路线南段。
- 样带 B 尚未有人采，观察为空，禁止用 A 的记录回填 B。

业务不变量（服务层强制，均有端到端核验脚本覆盖）：

1. 无有效现场签收凭据、却补填为周三旧时段的记录一律拒绝，不计旧时段采样；
2. 南段复核与补采齐备前，分段采用只能确认边界内两处（合计 **10 只、两个位置**），
   整条采用也被拒绝；任何路径都不得把三处合并为本期 **13 只**；
3. 复核员确认南段新边界并发出补采后，外业只能从原包提交**周四之后的新观察、
   新点位、新凭据**；复用 A-P3 点位/观察引用/周三凭据/周三时间均被拒绝；
4. 同一包 + 同一实地观察按凭据号/身份指纹幂等，重复导入不新增记录、不重复生成
   普查确认；分段/整条采用同样按作用域幂等，并向 `population_census` 镜像一行
   「已确认」普查记录（带包号、位置明细、现场实际时间）；
5. 跨样带导入（A 身份写入 B）被拒绝；B 无有效观察时不能采用；
6. 已采用样带详情与普查确认均可回查**包号**与各观察点的**现场实际时间**。

主要接口（主前缀 `/api/sampling-packages`，另提供
`/api/sampling-package` 与 `/api/sampling_package` 两套别名）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/sampling-packages` | 采样包列表（摘要） |
| `GET /api/sampling-packages/{ref}` | 回填详情：样带/观察点/凭据/更正/限制/任务/事件/确认/核验记录；`ref` 可为 id 或包号 |
| `GET /api/sampling-packages/{ref}/export?format=json\|csv` | 导出可供回填的采样包 JSON 外业文件或观察凭据 CSV |
| `POST /api/sampling-packages/{ref}/import` | 回填导入（`{observations:[...]}`、单条对象、导出包文档或裸数组；幂等 + 凭据/样带校验）；集合级 `POST /api/sampling-packages/import` 可直接回导导出文件 |
| `POST /api/sampling-packages/{ref}/handback` | 回交普查，保留 A 原始观察与现场依据 |
| `POST /api/sampling-packages/{ref}/boundary-corrections` | 登记边界更正与点位归属 |
| `POST /api/sampling-packages/{ref}/confirm-boundary` | 复核员确认南段新边界并发出补采任务 |
| `POST /api/sampling-packages/{ref}/resample` | 外业从原包提交南段补采（严格防 A-P3 冒充） |
| `POST /api/sampling-packages/{ref}/adopt-segmented` | 普查负责人分段采用边界内定位点（默认 A-P1+A-P2 → 10 只/2 位置） |
| `POST /api/sampling-packages/{ref}/adopt-whole` | 边界复核齐备后整条采用（排除越界周三 A-P3） |
| `POST /api/sampling-packages/reset` | 恢复内置场景种子（自检/演示用） |

通用资源接口同样可用：`GET /api/sampling_package`、`GET /api/sampling_package/1`、
`POST /api/sampling_package/1/actions`，动作名支持
`导出采样包`、`回交普查`、`分段采用`、`整条采用`、`确认南段新边界`。
业务规则失败沿用全站约定：HTTP 200 且 `{ok:false, message}`。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
