# ADR: 按后果域分档——研究档与执行档

- 状态:已采纳(2026-11-14)
- 关联:Issue [#35](https://github.com/laiyinyizao007/invest/issues/35)
- 相关:`docs/adr/20261111-discipline-enforcement.md`(纪律机制补缺)、`docs/adr/20261112-research-sandbox-groundwork.md`、`docs/adr/20261113-evolution-engine.md`(不可变宪法)

## 背景

全局 `~/.claude/CLAUDE.md` 的流程闸门按**改动规模**定档:改动 >10 行或跨多个文件 → 建 Issue、
开 worktree、生成 plan.md、双轮 codex 复核、代码与文档同一原子提交。

这套规格对**生产代码**是对的:改 `trading/runtime.py` 和改一个回测脚本,行数一样,
但坏掉的后果差着几个数量级。**规模不是风险的代理指标**。

策略研究恰恰撞在这条缝里。研究改动(写候选、调参、跑回测、出诊断报告)的规模与生产代码
一样,却付了同一份流程税;而它的产物**可以重跑、失败只影响结论、不动钱**。
用户提的原话是「做策略研究的时候为什么不是实盘也要这么多批准」——这个成本是真实的。

## 决策

**按「改完最坏能出什么事」分档,而不是按改动规模。**

### 1. 两档

| 档位 | 判据 |
|---|---|
| **研究域** | 只影响研究产物(候选代码、回测结果、诊断、报告、编排) |
| **执行域** | 可能影响真实委托/持仓/资金、风控底线、实盘准入批准链、凭据或部署 |

### 2. 判据由代码执行,不靠措辞

新增 `tools/check_domain.py`:按路径清单把每个文件判成 **研究域 / 不可降级 / 执行域**。
退出码 `0` 全研究域 / `1` 含执行域 / `2` 环境不可用(fail-closed:判不了等于不放行)。

**默认拒绝**:不在研究白名单里的路径一律判执行域。把新文件放进研究域必须显式改
`tools/check_domain.py`——那是需要 codex 复核的代码改动,不是随手一句话。

清单按**能力**编,不按目录划。判据一句话:**这个文件的内容(或它的缺席)会不会改变一道
真钱链路上的判定/授权/隔离/风控的结果?** 会 → 不可降级。

### 3. 实测:哪些文件真的在真钱链路上

清单不是拍脑袋写的,是**实测**出来的。做法:用 AST 算出仓库里每个文件
「自己定义或直接调用了哪些判定点」(`tools/verdict_graph.py`),
判定点 = `check_gate`(晋级门槛)、`check_live_admission`(实盘准入)、
`write_approval`(批准文件写出)、`record_approval`(批准账本写入)、
`screen_source`(静态筛查)、`check_instance_state`(风控底线运行期核对)、
`check_class`(候选类结构核对)。

实测结果推翻了几处「看起来是研究代码」的直觉:

| 文件 | 名字/位置像 | 实测它拥有 |
|---|---|---|
| `scripts/research_sandbox.py` | 研究沙盒 | **批准账本的唯一写入者** + 静态筛查 |
| `scripts/research_api.py` | 研究 API | 批准入口 + 筛查 + 类核对 |
| `scripts/research_approval_server.py` | 批准页 | 账本写入 + 筛查 |
| `scripts/research_gateway.py` | 网关 | 筛查(模型可见通道) |
| `risk/candidate_eval.py` | 评估聚合 | **直接调 `check_gate`** |
| `scripts/backtest_lib.py` | 回测引擎 | 回测跑完**核对风控底线** |
| `scripts/record_promotion.py` | 记录批准 | 调 `write_approval`(内部 `check_gate`) |

而**数据流**上的耦合 AST 看不见,必须靠人工清单补:
`risk/dsr.py`(门槛第 9 条 DSR 的计算)、`risk/plateau.py`(第 8 条 `on_plateau`)、
`risk/trial_ledger.py`(第 9 条的试验次数)、`scripts/research_grid.py`(算出的
`on_plateau` 进门槛)、`scripts/segment_windows.py` / `segment_ledger.py`
(测试段边界与「只看一次」登记)。

**两层都要有:图找得到的归图,图找不到的归清单。**

### 4. 研究域省什么、保留什么

省的是**审批仪式**,不是**质量闸门**:

| 环节 | 研究域 |
|---|---|
| P2 plan.md + plan-down | 跳过 |
| 结构化确认块 + 6/6 完备性清单 | 跳过 |
| Issue + worktree | 不强制 |
| G8 双轮 codex | **第一轮照做**;第二轮仅在碰 `risk/` 判定逻辑、沙盒代码或依赖变更时补回 |
| G1 文档原子提交 | 降级:CHANGELOG 记一笔;PROJECTWIKI 只在模块职责/接口变化时更新 |
| G9 覆盖率 | 沿用最低 70% |
| G14 副作用登记 | 只登记越出研究域的部分 |
| ADR 记录 | **保留** |
| 相关既有测试 | **照跑** |

### 5. 两档都不适用的规则(防的是「错」,不是「贵」)

G3 意图边界、G5 安全合规、G7 脱敏、G4 一致性、G8「两轮都做」、G12 学习闭环,
以及**代码内的全部实盘防线**(不可变宪法、`live_admission`、`promotion_gate`、
账户风控、沙盒静态筛查)。CI 闸门对所有 PR 生效,与分档无关。

**本决策不削弱任何一道代码内的防线,也不改它们的阈值。**

### 6. 升档规则

默认拒绝;不可降级 > 研究白名单 > 默认拒绝;清单查不到 → 执行域;中途越界立刻升档;
意图不改变档位;清单本身是代码(增删条目 = 执行域改动)。

## 为什么不直接改全局 CLAUDE.md

因为分档是**本仓库特有的**:别的仓库没有「不可变宪法 + 实盘准入 + 批准账本 + 测试段登记」
这套结构,「研究域」在这里有精确含义,在那里没有。而且全局文件是跨项目共享的,
不该被单个仓库的特例污染。

Claude Code 加载用户级规则在前、项目级在后,**两者冲突时都可能采纳,没有硬优先级**
(官方文档明确说明)。所以本仓库的 CLAUDE.md 不写「覆盖全局」,而是**逐条列出哪些全局规则
按哪一档执行**——不列出的部分沿用全局。这比赌优先级更可靠。

## 已知局限

1. **路径是后果域的代理指标,不是它本身。** 一个研究文件若被交易运行时 import,
   放行它就等于放行一条真钱链路。这条由 `tests/test_check_domain.py` 的
   **动态探针**兜住:测试真的算出生产入口的 import 闭包,断言它与研究白名单**不相交**。
   依赖图不会随仓库演进而失准,手写清单会。

2. **判定点分析认得出调用关系与「直接数据流」,认不出更绕的耦合。**
   - **调用关系**:文件自己定义或直接调用判定点 → `owned_sinks` 认得。
   - **直接数据流**:拥有判定点的文件从某个 import 进来的模块上**读属性**
     (如 `research_api.py` 读 `wf.DATA_FILE`)→ `all_gate_input_providers` 认得。
     这一支是第 1 轮 codex 的 H1 逼出来的。
   - **认不出的**:值经**第三个**模块中转才流进判定点(被拥有判定点的文件不直接读它);
     以及 `risk/dsr.py` / `risk/plateau.py` / `risk/trial_ledger.py` 这类
     **纯函数**——它们不调判定点,输出却是门槛第 9/8 条的输入,靠人工清单兜住。
   缓解:人工清单里逐条写了理由;`CLAUDE.md` §4 规则 7/8 兜住「文档声明防线」
   与「削弱研究脚本里的防线调用」两类内容判据;G8 第一轮 codex 复核是第三道眼力。
   **残余**:新引入的、绕一道中转的数据流耦合,不会被自动发现。

3. **「削弱型改动」这条规则只能部分机械化。** 路径判据抓得住「改了防线文件」,
   抓不住「在一个研究文件里悄悄放宽某项检查」。例如在 `risk/diagnosis.py` 里把某个
   阈值调松,路径上它仍是研究域。
   缓解:G8 第一轮 codex 复核照做(这是唯一能发现语义削弱的一关),
   且 §4 规定碰 `risk/` 判定逻辑时必须补回第二轮。
   **残余**:一个刻意改语义、且第一轮 codex 没看出来的削弱,仍可能漏过。

4. **文档主题升档规则靠人判断。** 分档器只认路径,不认文档写了什么。ADR/方案文档判研究域,
   但如果某次文档改动**声明或修改了一条防线的口径**,必须由人或代理识别出来并升档
   （CLAUDE.md §4 规则 7）。这是内容判据,机器判不了。
   这条不是装饰:本仓库已经吃过一次亏——ADR 里写着「已加固」,代码里其实没接线,
   外部审查便报「无问题」。所以规则 7 明确写了「只改文档不改代码 = 升档」。

5. **清单会过时。** 新的研究文件要进白名单必须改 `tools/check_domain.py`。
   这有一道好处(改清单 = 执行域改动 = 要复核),也有一个坏处(新增研究文件多一步手续)。
   动态探针会持续检查白名单里的**单文件**是否真实存在,防止清单里躺着已删除的文件——
   否则新建同名文件会自动获得研究域待遇。
   **目录前缀**(`RESEARCH_DIRS`)不做存在性校验:其中 `pending_strategies/`、
   `data/research/`、`data/research-control/`、`data/results/` 是 **gitignore 的
   运行时目录**,在干净的 worktree 里本来就不存在(已实测确认),校验它们会误报。
   代价:一个已删除的目录前缀会静默留着,直到有人往里放文件——但那属于
   「新建研究文件」,按上面那条本来就要改清单。

6. **本决策只管流程,不管代码。** 它减少的是改动的**审批成本**,不是缺陷的**检出能力**。
   代码内的防线与 CI 闸门一个都没动。

7. **`--diff` 看不见 gitignore 的文件。** `git status --porcelain` 不列被忽略的路径,
   所以改了 `.env`(本机凭据档案,按设计不入库)之后 `--diff` 仍报「没有改动」→ exit 0。
   这是 git 的行为,不是分档器的 bug:**被忽略的文件本就不在版本控制里**,
   而分档判的是「这次提交改了什么」。
   凭据类路径要分档得**显式传路径**(`python tools/check_domain.py .env`),
   清单里的 `.env*` 条目就是为这个准备的。

8. **守卫工具自身只能靠人工清单保护。** `tools/verdict_graph.py` 与
   `tools/check_mutations.py` 是「谁拥有判定点」「清单有没有被测住」的**裁决者**,
   已列入不可降级清单。但**清单本身**仍是手写的:把它改小(少列一条判定点)这件事,
   只有「`VERDICT_SINKS` 集合必须与预期一致」那条断言与 codex 复核能发现。
   这是本设计的**固有上限**:分档器不能自己审自己。

9. **三轮复核推翻的都是「我自己写的『已核对』。** 见下节。

## 实现状态

- `tools/check_domain.py`:仅标准库,不 import bootstrap(不装交易环境也能跑)。
  打印前把 stdout/stderr 重配成 utf-8 + `errors="replace"`——Windows 控制台默认
  cp1252,不改会直接抛 `UnicodeEncodeError`(codex 第 1 轮的 M5)。
- `tools/verdict_graph.py`:判定点的**函数级** AST 分析(纯标准库)。
  判据是**直接归属**(自己定义或直接调用),不是传递可达——
  传递可达会把助手的判定算到调用者头上(误伤),而**误伤的探针等于没有探针**。
  另有一支**数据流**分析(见下「已知局限」第 2 条)。
- `tests/test_check_domain.py`:**107 条**,含双向探针(放行 + 拦截)、
  全仓不变量(调用关系 + 数据流两支)、探针自身的准确性夹具。
- `CLAUDE.md`:本仓库的分档规则与两档流程对照表。
- CI:`research-guard.yml` 的 ruff 清单与测试清单**已**纳入这三个新文件;
  另加一步**分档器冒烟**(用 `PYTHONIOENCODING=cp1252` 跑真实 CLI,验退出码语义)
  ——只有单元测试的话,CLI 那条路径(--diff 读 git、打印中文、按退出码表态)
  在 CI 上从没被跑过(codex 第 1 轮的 M4)。

### 探针的变异验证

探针本身会被证伪,否则它只是一段好看的断言。**变异验证已变成可复算的脚本**
`tools/check_mutations.py`:它把仓库复制到临时目录(在副本上做变异,真工作树全程不动),
逐个施加变异并检查两件事——**每种变异都被测试抓住**、**每种变异都真的翻转了判定**。

```bash
python tools/check_mutations.py            # 跑全部变异
python tools/check_mutations.py --verify   # 另核对「本表的变异集合 == 脚本里的变异集合」
```

| 变异 | 见证路径(变异前后分档结果必须翻转) |
|---|---|
| 删掉 `trading/` 的不可降级条目 | `trading/runtime.py` |
| 把 `risk/live_admission.py` 移出不可降级 | `risk/live_admission.py` |
| 把 `risk/candidate_eval.py` 移出不可降级 | `risk/candidate_eval.py` |
| 把 `scripts/research_sandbox.py` 移出不可降级 | `scripts/research_sandbox.py` |
| 把 `scripts/backtest_lib.py` 移出不可降级 | `scripts/backtest_lib.py` |
| 把 `scripts/walk_forward_optimizer.py` 移出不可降级 | `scripts/walk_forward_optimizer.py` |
| 把 `scripts/research_grid.py` 移出不可降级 | `scripts/research_grid.py` |
| 把 `scripts/research_api.py` 移出不可降级 | `scripts/research_api.py` |
| 把 `scripts/optimize.py` 移出研究白名单(落回默认拒绝) | `scripts/optimize.py` |
| 把整个 `scripts/` 放进研究**目录**白名单 | `scripts/some_brand_new_thing.py` |
| 把 `risk/ledger_chain.py` 移出不可降级 | `risk/ledger_chain.py` |
| 把 `risk/ledger_admin.py` 移出不可降级 | `risk/ledger_admin.py` |
| 把 `scripts/research_ledger.py` 移出不可降级 | `scripts/research_ledger.py` |
| 把 `tests/test_fs_capability_closure.py` 移出不可降级 | `tests/test_fs_capability_closure.py` |
| 把 `tests/test_research_mcp.py` 移出不可降级 | `tests/test_research_mcp.py` |
| 把 `tests/test_research_products.py` 移出不可降级 | `tests/test_research_products.py` |
| 把 `tools/check_domain.py` 移出不可降级 | `tools/check_domain.py` |
| 把 `tools/check_ci_ran.py` 移出不可降级 | `tools/check_ci_ran.py` |
| 把 `tools/check_guard_mutations.py` 移出不可降级 | `tools/check_guard_mutations.py` |
| 把 `tests/guard_roster.json` 移出不可降级 | `tests/guard_roster.json` |
| 把 `tests/test_check_ci_ran.py` 移出不可降级 | `tests/test_check_ci_ran.py` |
| 把 `tests/test_check_guard_mutations.py` 移出不可降级 | `tests/test_check_guard_mutations.py` |
| 把 `tests/test_research_profile_check.py` 移出不可降级 | `tests/test_research_profile_check.py` |
| 新建一个直接调 `check_gate` 的文件(不入库) | 该新文件自身 |

**表里不写「变红几条」**——那个数字随本文件的用例数变化(每加一条用例就变),
写进文档就必然过期:CI 上已经因此红过两次(数字对不上、标签对不上)。
**有意义且稳定**的是两件事,都由脚本在 CI 上每次实跑:
①每种变异**都**被抓住(有一条没被抓住 → 脚本退出码 1 → 关卡红);
②每种变异**都真的翻转了判定**(见证路径的档位变了)——否则它只是空操作。
`--verify` 另核对「本表列出的变异集合 == 脚本里的变异集合」,防止文档与实现各说各话。
第 49 轮起这个核对是**双向**的(本表**多写**一行也红——文档比实现乐观是最容易骗过
后来人的一种偏差)、**只看本表所在的那一节**(别的表里的一行不能顶替本轮标签),
并且**逐格**归一化(只去反引号与成对的 `**`,**不去掉单个 `*`**——
`except*` 里的星号是语法的一部分)。
核对口径与纪律守卫那套**共用同一份实现**(`check_mutations.verify_mutation_table`)。

最后一条尤其重要:它证明这条不变量对**尚未入库的新文件**也生效
(扫描含 `git status --porcelain -uall` 的未跟踪文件,而不只是 `git ls-files`)。
**`-uall` 不可省**:不带它,git 会把未跟踪的整个目录折叠成一行 `?? newpkg/`,
目录里的文件就看不见了(codex 第 1 轮的 M1)。

## 第 1 轮 codex 复核的发现与处置

本 ADR 与实现经 codex CLI 第 1 轮复核(2026-11-14)。发现 2 条 High、5 条 Medium、
6 条 Low。**逐条独立复现后**的处置:

| 编号 | 问题 | 处置 |
|---|---|---|
| **H1** | `scripts/walk_forward_optimizer.py` 判研究域,但它的 `DATA_FILE` / `build_windows()` 经 `research_api.py:887-890` → `run_gate` → `check_gate` **决定门槛的评估窗口与数据** | 已移入不可降级;并新增**数据流探针**(见下)自动覆盖这一类 |
| **H2** | `verdict_graph` 对 `from X import f as g` 后调 `g(...)` 的形态**漏报** | 已修(裸名字分支查别名表);补了三种调用形态的夹具 |
| **M1** | 未跟踪**目录**里的文件不被扫描(`git status` 缺 `-uall`) | 已改 `-uall`(两处) |
| **M2** | 「生产闭包不相交」那条的模块解析器不认 `scripts/` 裸模块导入,`scripts/bootstrap.py` 漏在闭包外 | 已统一口径;闭包从 17 项变 18 项 |
| **M3** | 文档三处不实(变异条数、白名单存在性校验范围、点名了没有该调用的文件) | 已逐条订正 |
| **M4** | 分档判定在 CI 里没有任何机器强制点 | 已加分档器冒烟关卡 |
| **M5** | Windows cp1252 控制台上 CLI 直接崩 | 已加 stdout/stderr 重配;补了 `PYTHONIOENCODING=cp1252` 的回归用例 |

### H1 引出的能力升级:数据流探针

H1 暴露的是**一整类**耦合:模块**不调用**判定点,但它的**值**被喂进判定点。
只认调用关系永远抓不到这一类。

于是新增 `verdict_graph.all_gate_input_providers`:在**拥有判定点**的文件里,
找出「从 import 进来的模块上读取的东西」(如 `wf.DATA_FILE`),被读到的那些模块
就是判定输入的提供者,必须与判定点同级受保护。

新增不变量 `test_every_gate_input_provider_is_never_downgrade` 自动覆盖这一类——
**不再依赖人手写一条断言去钉某个文件**。

**这一支仍然有边界**:它只看「拥有判定点的文件」直接读到的值。
若某个值经**第三个**模块中转才流进判定点,这一支看不见。
实测 `research_api.py` 是直接读 `wf.DATA_FILE` 的,所以抓到了。

## 第 2 轮 codex 复核的发现与处置

第 1 轮的 12 条发现经独立复现**全部真修**(逐条复验证据见第 1 轮报告)。
第 2 轮复核(2026-11-14,同样逐条独立复现)在此基础上发现:
**1 条 Critical(修复引入的)、3 条 Medium、5 条 Low**。

| 编号 | 问题 | 处置 |
|---|---|---|
| **C-1** | **新加的 CI 冒烟关卡在两条触发路径上都会让 CI 永久变红**:`pull_request` 事件下浅克隆没有 `origin/main` → `git diff` rc=128 → 分档器 exit 2 → 关卡红;push 到 main 时 base==HEAD、diff 为空 → 分档器 exit 2 → 关卡红。根因:「没有改动」与「环境不可用」共用退出码 2 | ①checkout 加 `fetch-depth: 0`(与 constitution-guard.yml 同口径);②`--diff` 成功但**改动集为空** → 打印说明并 **exit 0**;只有 git 读取失败才 exit 2。**已用真实 CLI 在模拟检出里复现并复验两条路径** |
| **M-1** | 新数据流探针对 `from X import DATA_FILE` 这种**函数式 import** 漏报(只认模块别名 + 属性)——同一份代码换个 import 写法就绕过整条探针 | 已修(裸名字读取也记来源模块);补了三种 import 写法的夹具 |
| **M-2** | 数据流探针**过度包含**:「读了任意属性」太宽,`research_console.reconfigure_stdio`(控制台编码 helper)也被算成门槛输入。若拥有判定点的文件读了某个**研究文件**的属性,那个研究文件会被强制升级为不可降级 → **研究档被侵蚀** | 已收窄:排除**语句位置的纯副作用调用**(结果没人用)。实测 provider 集合从 25 降到 24,且 `research_console.py` 已不在其中;`walk_forward_optimizer.py` 仍在 |
| **M-3** | ADR 变异表里 3 行数字不可复现、1 行**变异描述写反了**(「把 optimize.py 挪进白名单」——它本来就在白名单里) | 变异验证改为**可复算的脚本** `tools/check_mutations.py`:复制仓库到临时目录、逐个施加变异、数 FAILED 行数;ADR 表格按脚本实测重写,`--verify` 可核对 |
| **L-1** | CLI 改吐 UTF-8 后,`test_cli_exit_codes` 按 locale(cp1252)解码 → 解码失败 → stdout 变 None → 那个用例**空跑通过**(只看退出码),还抛线程警告 | 已加 `encoding="utf-8", errors="replace"`,并断言 stdout 里确实有「研究域」「不可降级」 |
| **L-2** | 「文档条数必须是真的」那条断言按行 + 不区分数字,同一行第二个「N 条」会误报;且只查含文件名的行 | 已收紧为**只取该行的第一个数字**,并对「文档里提到本文件但没写条数」也报错 |
| **L-3** | ADR 的 provider 清单写「10 个」却列了 11 个名字,且含并不在集合内的 `research_gateway.py` | 已按实测重写 |
| **L-4** | 目录前缀的「拼写近似」检查对 8 个前缀里 6 个**不可达**(拿整段路径比单段目录名) | 已换成**穷尽**判据:每个前缀必须**要么是真实存在的目录、要么是 gitignore 的运行时目录**;两者都不是 → 写错了。**踩过的坑**:`git check-ignore` 对**不存在**的路径会给假匹配(退出码 0),必须探目录**里面的一个文件**才有意义 |
| **L-5** | `tools/bisheng/run_v*.py` 经 subprocess 调 `research_api approve`,`run_v3.py` 硬编码另一仓库的绝对路径 | **未处置**:与本 Issue 无关(既有问题),但「`tools/bisheng/` 判研究域」与「批准链属执行域」的口径张力需交代 → 见下「已知局限」第 7 条 |

### 第 2 轮之后的口径交代:批准链与研究域的张力

`tools/bisheng/` 判研究域,但它的 `run_v1/v2/v3.py` 会用 subprocess 调
`research_api.py approve`。**当前挡得住**:`approve` 在非 TTY 下拒绝
(`research_api.py:569-571`),且要求人粘贴**完整 64 位 sha256**(`:579`)——
自动化调用拿不到批准权(这正是带外批准设计的用意)。

但这条张力是真实存在的:一个「只产出结论」的目录里,藏着一个通往批准链的调用。
**处置**:不把 `tools/bisheng/` 整片挪进执行域(那会让研究档失去意义——
毕昇编排脚本本身确实只产出工作流定义),而是在 `CLAUDE.md` §4 规则 8 里
明确写出「**削弱研究脚本里的防线调用一律升档**」这条内容判据,
把「研究域文件调用批准链」这件事纳入人工判断。
`run_v3.py` 的硬编码绝对路径是既有问题,不在本 Issue 范围,已如实登记。

## 第 3 轮 codex 复核的发现与处置

第 2 轮的 9 条经独立复现:7 条真修、1 条**部分修**、1 条未修(bisheng,已登记)。
第 3 轮在此基础上发现 **2 Critical / 1 High / 2 Medium / 4 Low**——
两条 Critical **都在第 2 轮新加的 `tools/check_mutations.py` 里**,
即「用一个新的守卫工具去守旧的守卫工具,而新工具自己没人守」。

| 编号 | 问题 | 处置 |
|---|---|---|
| **C-1** | `check_mutations.py` 在 **Windows(cp1252)必崩**——第 1 轮 M5 的**原样复发**:同样的缺陷在 `check_domain.py` 里修过,新写的脚本里又带进来一次。第二处更隐蔽:`_run_tests` 用 `PYTHONUTF8=1` 逼子进程吐 UTF-8,却用 `text=True` 按 locale 解码 → 解码失败 → stdout 变 None → `.splitlines()` 崩。**CI 在 Linux(UTF-8)下全绿,只有主力开发环境会崩** | 已加 `_reconfigure_stdio()`(与 `check_domain.py` 同口径)+ 子进程一律 `encoding="utf-8", errors="replace"`;补了 cp1252 回归用例 |
| **C-2** | `--verify` **什么都不检查**:拿脚本里的裸标签去匹配 ADR 的 Markdown 行(带反引号)→ **11 个标签全部匹配不上** → 恒打印「一致」→ CI 里一个**纯假绿灯**。端到端铁证:把 ADR 表每个数字改成 999,仍输出「一致」exit 0。另有「正则要求 `\| N \|` 而末行是 `\| 1(...) \|`」与「缺行不报错」两个叠加缺陷 | 已改为**去掉反引号后匹配** + 取该行**第一个数字** + **断言行数齐全**(找不到标签即红)。并补了直接测这个函数的用例(数字写错 / ADR 缺行 → 必须返回失败) |
| **H-1** | 变异表有一行是**空操作**:`RESEARCH_FILES` 用**精确成员判断**,把 `"scripts/"` 塞进去等于「把 optimize.py 移出白名单」——与上一行重复。测「有没有测试变红」识别不出空操作 | 已把那一行改成动 `RESEARCH_DIRS`(目录前缀语义在那儿);更要紧的是**给每条变异加了「见证路径」**:变异前后它的分档结果必须不同,否则判定为空操作并失败 |
| **M-1** | 两个**守卫工具自身**(`verdict_graph.py`、`check_mutations.py`)不在不可降级清单里;且实测从 `VERDICT_SINKS` 删掉 `check_class` → **0 条测试失败**(准确性夹具没点名全部判定点) | 已把两个守卫工具列入不可降级;并加了断言:`VERDICT_SINKS` 的集合必须与预期完全一致(增删判定点必须同时改夹具并说明理由) |
| **M-2** | `CHANGELOG.md` 的变异计数没跟上(第 2 轮只改了 `CLAUDE.md`),且还列着那个空操作场景 | 已按脚本实测重写 |
| **L-1** | 变异脚本按**整行(含注释)**匹配锚点:改行尾注释一个字 → 锚点命中 0 → CI 变红,报错 cryptic | 已改为按**引号内的路径 token** 定位 |
| **L-2** | 探针用例往真工作树写固定名文件:中断后残留逐次堆积(每个残留都是未跟踪的 `scripts/` 文件,会让 `--diff` 判执行域) | 已改为**随机后缀 + 用完即删** |
| **L-3** | `check_mutations.py` **零测试覆盖** | 已补 3 条(规格可落地性 / `--verify` 真的能抓到错数字 / cp1252 不崩) |
| **L-4** | `--diff` 看不见 **gitignore 的文件**(如 `.env`):改了凭据文件后 `--diff` 仍报「没有改动」→ exit 0 | **如实登记为已知局限**(见下第 8 条):gitignore 的文件本就不在版本控制里,`--diff` 只能看版本化的改动;凭据类路径靠**显式传路径**分档 |

## 第 4 轮 Sourcery 复核的发现与处置

codex 三轮之后,又经 Sourcery(自动复核)一轮。两条实质发现:

| 编号 | 问题 | 处置 |
|---|---|---|
| **S-1** | **fail-open 口子**:`python` 遇到未捕获异常时退出码是 **1**,而 1 在本工具的语义里是「判为执行域」(**正常结果**)。于是「分档器自己崩了」与「分档器说这是执行域」在 CI 眼里**完全一样**——崩了也照样放行 | 两道防线:①CLI 入口改为 `_cli()`,任何未预期异常归到 **2**(环境不可用,fail-closed);②CI 的冒烟关卡除退出码外,还要求输出里有「总判定:」这一行——崩了就没有结论行,照样红。语义自洽了:**退出码 1 = 我确实判出了执行域;退出码 2 = 我没能给出判断** |
| **S-2** | 「削弱型改动一律升档」只**列举**了具体调用,没有总则——削弱型改动若不落在列举里就没有升级依据 | 已改为**先立总则**(少做一次检查 / 把「拒绝」改成「告警后继续」/ 阈值调松 / fail-open / 让不可能变可能),已知易踩处只作**示例**附在后面,并写明「拿不准 → 升档」 |

另有三条「subprocess 实参不是静态字符串」的安全告警:经核为**误报**——
那些实参全部来自本地常量且不经 shell(`shell=False` 是默认),外部输入进不来;
已在代码里写明理由,免得下次又有人当真。

## 合并到 main 之后才暴露的缺口(第 5 轮)

合并 PR #38 之后,**main 上的 Research Guard 直接变红**——而 PR 的 CI 是绿的。
根因:冒烟关卡要求输出里有「总判定:」这一行(第 4 轮 S-1 加的),但
**「没有改动」那一支没打印它**。

而那一支正是 **push 到 main** 时走的:base==HEAD、diff 为空、工作树干净。
PR 路径永远有改动(base != HEAD),所以这条分支**在 PR 的 CI 上从来没被走到**。

本地推理说「push 到 main → exit 0」是对的——**退出码对,输出形状不对**。
三轮 codex + 一轮 Sourcery 都没抓到它,因为它们验证的都是 PR 路径。
**它是在真的 push 到 main 之后才暴露的。**

教训:**「合并前全绿」不等于「合并后全绿」**——两条路径走的是不同的分支。
任何按 base 与 HEAD 关系分叉的逻辑,两种都要单独验。

修法:「没有改动」那一支也打印「总判定: 无改动(无需分档)」——
让**每次成功运行**都以一行结论收尾,关卡的要求就恒成立。并补了回归用例钉住它。

### 多轮复核的共同教训

四轮下来,被推翻的都是**我自己写的「已核对」**:
第 1 轮推翻了「清单按能力编」,第 2 轮推翻了「数据流探针自动覆盖」,
第 3 轮推翻了「变异验证可复算」与「CI 里有强制点」,第 4 轮(Sourcery)推翻了「CI 关卡是 fail-closed 的」。
每一轮的发现都不是「方向错了」,而是**「我声称的强度比实际强度大」**。

因此本 ADR 现在的规矩是:
- 任何「已覆盖 / 已验证 / 已复算」的措辞,都必须有一条**能在别处跑出同样结果**的机器检查;
- 探针自身要有**反向**验证(准确性夹具、变异验证、cp1252 回归);
- 数字(测试条数、变异条数、provider 数量)一律**由脚本实测**,文档只引用不手写。

## 第 47 轮补记:#31 分支引入的账本链与两个新增用例

Issue #31(候选能力收口)给仓库引入了三个新模块,并让一个既有用例改为**走唯一的写入者**。
合并 main 的分档器之后,两条全仓不变量立刻变红——这是**它们在正常工作**,不是误报:

| 文件 | 为什么必须不可降级 | 哪条探针抓住它 |
|---|---|---|
| `risk/ledger_chain.py` | 批准/试验账本的哈希链与外置锚点;批准账本的内容被实盘准入消费 | 数据流探针(`research_sandbox` 是判定点,它的值被喂进去) |
| `risk/ledger_admin.py` | 人工迁移/重置两本账本,**能重写批准账本** | **图找不到** ⇒ 由 `tests/test_check_domain.py` 的点名断言兜住 |
| `scripts/research_ledger.py` | 上面那个入口的 CLI 把手 | 同上 |
| `tests/test_fs_capability_closure.py` | 核心防线套件,直接调 `screen_source` / `record_approval` | 调用关系探针 |
| `tests/test_research_mcp.py` | 批准状态用例改为走 `record_approval`(唯一写入者) | 调用关系探针 |
| `tests/test_research_products.py` | Issue #29 候选格式补丁的用例,**直接调** `screen_source`(验证新提示词产出的候选真的过静态筛查) | 调用关系探针 |

两条不变量**各自覆盖一半**,剩下的靠**人工清单 + 点名断言**——这是本 ADR 一贯的
「图找得到的归图,图找不到的归清单,两层都要有」。

**这次改动本身是执行域改动**(清单就是代码):走完整流程 + codex 双轮复核。
它**不放松**任何防线——加进去的六条全部是**收紧**(把默认拒绝写死成不可降级),
且每条都配了变异:从清单里删掉它,变异验证脚本必须看到**测试变红**。

教训(与前几轮同源):**清单是会随仓库演进而失准的**,新增文件不会自动进清单。
全仓不变量把这件事从「靠人记得」变成「机器拦」——代价是新分支必须先补清单才能过 CI,
这正是它应有的摩擦。

## 第 48 轮补记:分档器自己、以及「真的跑了吗」那一族闸门

第 48 轮给仓库加了三样东西:CI 侧的「真的跑了吗」闸门(`tools/check_ci_ran.py`)、
它据以核对的那份**机器可读名单**(`tests/guard_roster.json`)、以及把纪律守卫的
「变异必须变红」变成可复算脚本的脚手架(`tools/check_guard_mutations.py`),
外加它们各自的守卫用例。

按本 ADR 的判据一句话——**这个文件的内容(或它的缺席)会不会改变一道判定/授权/隔离/风控的结果**——
它们全部属于「会」:

| 文件 | 它拥有什么 | 为什么图找不到 |
|---|---|---|
| `tools/check_domain.py` | 「什么算执行域」这个判定点**本身** | 判定点清单不在 `verdict_graph.py` 的 `VERDICT_SINKS` 里(那些是真钱链路的判定点) |
| `tools/check_ci_ran.py` | 「CI 上那条防线到底跑没跑」的判定点 | 同上:它判的是**覆盖**,不是钱 |
| `tests/guard_roster.json` | 上面那个判定点的**输入**(哪些用例必须真跑) | 数据文件,不被 import |
| `tests/test_check_ci_ran.py` | 上面那个判定点的守卫用例 | 用例文件 |
| `tools/check_guard_mutations.py` | 「纪律守卫有没有松」的判定点 | 同上 |
| `tests/test_check_guard_mutations.py` | 上面那个脚手架**自己的**守卫用例 | 用例文件 |

三条要说明的:

1. **`tools/check_domain.py` 此前**并不**在不可降级清单里**(只有 `verdict_graph.py` 与
   `check_mutations.py` 在)。它此前靠「默认拒绝」落进执行域——**结论对,但口子开着**:
   不可降级优先于研究白名单,列进清单才真正堵住「把它塞进 `RESEARCH_FILES`」这条路。
   顺带更正:项目 `CLAUDE.md` 里那句「守卫工具自身也在不可降级清单里」此前**只有一半是真的**,
   这正是本仓库的老教训(写下的防线要在代码里真的接线)。
2. **这一族文件的共同点**是它们判的是「**缺陷能不能被发现**」,不是「钱会不会动」。
   把它们降级到研究域,等于让「削弱检出能力」的改动免走完整流程——那正是本 ADR §4
   「任何削弱型改动一律升档」要拦的那一类。
3. **这次改动是执行域改动**(清单就是代码):走完整流程 + codex 双轮复核。
   它**不放松**任何防线——加进去的六条全部是**收紧**,且每条都配了变异
   (从清单里删掉它 ⇒ 变异验证脚本必须看到**测试变红**;见上表的变异集合)。


