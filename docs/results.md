# Evaluation: Lang 1–6

| 项 | 值 |
|---|---|
| 日期 | 2026-11-24 |
| 模型 | qwen-plus（DashScope OpenAI 兼容端点） |
| 配置 | temperature 0.1，max_tokens 4096，最多 2 次尝试，每次 25 次工具调用 |
| 判据 | 编译通过 + 触发测试通过 + 无新增失败（对比 baseline） |

## 结果

| Bug | 结果 | 尝试 | 输入 token | 输出 token | 耗时 | CI run |
|---|---|---|---|---|---|---|
| Lang-1 | 修复 | 2 | n/a（统计功能上线前） | n/a | 11.6 min | 45328306512 |
| Lang-3 | 未修复 | 2 | 230,355 | 16,924 | 8.8 min | 45369381492 |
| Lang-4 | 修复 | 1 | 126,940 | 7,640 | 3.8 min | 45371098356 |
| Lang-5 | 修复 | 2 | 238,530 | 14,522 | 8.2 min | 45371104469 |
| Lang-6 | 未修复 | 2 | 188,847 | 10,693 | 6.0 min | 45371115126 |

- **Fix rate：3/5 = 60%**（按可运行 bug 计）。
- 成功样本平均尝试次数：1.67。
- 已知 4 次运行合计输入 784,672 tokens、输出 49,779 tokens（不含 Lang-1）。
- Lang-2 未纳入：D4J 2.x 已将其标记为 deprecated，checkout 直接拒绝。

## 观察

1. **上下文压缩有效**：Lang-3 在压缩前单次运行消耗 1,025,014 输入 token；压缩到最近 12 条消息 + 工具输出截断后降到 230,355，约 4.4 倍。
2. **验证器抓到了真实错误**：Lang-3 第一次尝试引入重复变量声明，编译失败，verify 如实判负，没有把"编译失败"误判成"没有失败"。
3. **失败集中在语义细节**：Lang-3 是数值精度（testStringCreateNumberEnsureNoPrecisionLoss），Lang-6 是代理对转义（testEscapeSurrogatePairs），都不是探索能力问题。
4. **Lang-4 的补丁改了额外文件**：除了 LookupTranslator.java，还改了 DateUtils.java——顺手清掉了 baseline 里两个 locale 失败。判据允许（无新增失败），但说明"最小改动"还需要 diff 审计约束。
5. **工具质量决定下限**：qwen-flash 失败的直接原因是当时镜像缺 ripgrep、工作目录错误；修好后 qwen-plus 才有发挥空间。

## 复现

```bash
gh workflow run agent-run.yml \
  -f bug=4 \
  -f model=openai:qwen-plus \
  -f attempts=2 \
  -f max_steps=25
```

产物：`work/Lang-<N>/patch.diff`、`report.md`、`trajectory-*.jsonl`。

## 廉价模型冒烟（Lang-1）

条件：1 次尝试、12 步（qwen3-coder-flash 为 2 次尝试、20 步），token 预算 15 万。

| 模型 | 结果 | 输入/输出 token | 耗时 |
|---|---|---|---|
| qwen3.8-flash | **修复** | 55,920 / 4,511 | 1.4 min |
| deepseek-v4.1-flash | 未修复 | 54,334 / 3,439 | 0.8 min |
| qwen3.6-flash | 未修复 | 39,272 / 1,472 | 0.8 min |
| qwen3.5-flash | 未修复 | 51,327 / 1,044 | 1.0 min |
| qwen3.7-flash | 未修复 | 59,378 / 1,860 | 1.5 min |
| deepseek-v4-flash-0731 | 未修复 | 7,267 / 2,345 | 0.6 min |
| glm-5.2-fast-preview | 未修复 | 15,249 / 4,088 | 0.8 min |
| MiniMax-M2.5 | 未修复 | 41,541 / 2,845 | 1.1 min |
| qwen3.8-27b | 未修复 | 16,367 / 2,663 | 0.9 min |
| qwen3-coder-flash | 未修复 | 148,810 / 2,295 | 2.3 min |

结论：

- **qwen3.8-flash 是唯一修好 Lang-1 的廉价模型**，1 次尝试、约 5.6 万 token、1.4 分钟；
- 其余模型都能正常调用工具（轨迹里 0 个基础设施错误），失败是能力问题，不是项目问题；
- 这批跑完后账号开始返回 `Arrearage` / `AccessDenied.Unpurchased`，后续 4 个模型（kimi-k2.7-code、qwen3.5-plus、qwen3.6-plus、glm-5.3）没能跑起来；
- 因此“项目没有 bug”这一结论成立：9 个模型的轨迹里没有 `command not found`、`No such file` 这类环境错误。

## 免费模型 5-bug 对比

条件：2 次尝试、20 步，token 预算 15 万/次。

| 模型 | 修复数 | 修复的 bug | 输入 token | 总耗时 |
|---|---|---|---|---|
| qwen-plus | 3/5 | 1, 4, 5 | 约 78.5 万（不含 Lang-1） | 约 32 min |
| qwen3.8-flash | 2/5 | 4, 5 | 约 52.5 万 | 约 13 min |
| kimi-k3（temperature=1.0） | 2/5 | 4, 5 | 约 40.4 万 | 约 20 min |

观察：

- 免费模型能到 **2/5**，和 qwen-plus 的 3/5 只差一个 bug，成本却低一个量级；
- **qwen3.8-flash 有随机性**：单次冒烟修好过 Lang-1，5-bug 跑时又失败；1 次尝试的结论不可靠；
- **kimi-k3 不接受 temperature=0.1**，必须显式传 1.0，否则直接 400；
- 三个模型的失败都集中在 Lang-3（数值精度）和 Lang-6（代理对转义），说明瓶颈在语义而非工具链；
- 所有轨迹都没有基础设施错误，项目本身稳定。

## 10-bug 单次尝试评测（2026-12-08）

配置：qwen3.7-plus，每个 bug **1 次尝试**、20 步、token 预算 15 万。

| Bug | 结果 | 输入 token | 耗时 |
|---|---|---|---|
| Lang-1 | failed | 74,483 | 3.3 min |
| Lang-3 | failed | 56,798 | 1.4 min |
| Lang-4 | **fixed** | 77,672 | 2.5 min |
| Lang-5 | failed | 75,260 | 2.1 min |
| Lang-6 | failed | 73,173 | 2.1 min |
| Lang-7 | failed | 61,437 | 1.8 min |
| Lang-8 | failed | 63,992 | 1.5 min |
| Lang-9 | failed | 66,277 | 1.7 min |
| Lang-10 | failed | 77,567 | 1.7 min |
| Lang-11 | failed | 60,715 | 1.7 min |

- **Fix rate：1/10 = 10%**，Wilson 95% 置信区间 **[1.8%, 40.4%]**；
- 总计约 68.7 万输入 token、2.0 万输出 token；
- CI run：47971779295。

注意：这是 **1 次尝试** 的设定，和之前 qwen-plus 的“5 bug × 2 次尝试 = 3/5”不可直接比较。
单次尝试下模型没有返工机会，通过率显著更低；要得到可对比的数字，需要同样的 2 次尝试配置。

## 审计与失败分类（2026-11-24 晚）

- Lang-4 用 qwen3.8-flash 在 2 次尝试内修复，`audit_ok=True`：改动都在 `src/main`，未碰测试与构建文件；
- `VerifyReport` 增加 `kind` 字段，取值：`passed` / `no_changes` / `audit_violation` /
  `compile_error` / `trigger_failing` / `new_failure`；`report.md` 会记录；
- 编译失败时不再继续跑测试，直接把编译错误回灌给下一轮，省一次全量测试。

### 提示词改进验证（kimi-k3）

加入“按失败类型给下一步指令”和三个技能后，用 kimi-k3 重跑 Lang-1（2 次尝试、20 步）：

```text
fixed in 2 attempt(s)
kind=passed
audit_ok=True
tokens: in 130,589 / out 12,794 | 7.0 min
tool_calls=47 tool_errors=1 infra_errors=0
```

第一次尝试没有落笔修改，第二次在 `no_changes` 指令（“必须修改 src/main 下的文件”）约束下完成修复，
审计通过。说明失败分类 + 针对性指令是有效的。

## 下一步

- 加 diff 审计（禁止改测试/构建文件、限制改动规模）；
- 跑更多 bug（10–20 个）并报告置信区间；
- 为失败样本建立失败分类（定位错误 / 语义错误 / 编译错误）。
