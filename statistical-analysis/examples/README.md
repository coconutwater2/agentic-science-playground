# 合成最小调用示例

**本目录全部是合成接口示例，不是 UCI 正式案例、隐藏测试、标准答案或平台对照结果。**

## 输入

`input.csv` 含 20 条源记录：三个独立组 A/B/C、一个后续完全重复行和一个缺失 `response`。`x/y` 为带确定性扰动的数值变量。规则明确授权删除后续精确重复行；缺失不插补，IQR 异常不会自动删除。

`rules.json` 固定四项分析：

1. 按组描述 `response`；
2. 三组 Welch ANOVA、全配对 Welch 事后检验及 Holm p 校正，生成箱线图；
3. `x/y` Pearson 与 Spearman 相关，各自方法家族内校正；
4. `y ~ x` OLS，生成残差—拟合图与 Q-Q 图。

## 调用

从 Skill 根目录执行：

```bash
python3 scripts/design_aware_stats.py \
  --rules examples/rules.json \
  --output-dir /app/work/synthetic-stats-output
```

随后仅在演示最终校验器时复制示例结果：

```bash
cp examples/result.example.json /app/work/synthetic-stats-output/result.json
python3 scripts/validate_analysis_result.py \
  --case examples/case.json \
  --output-dir /app/work/synthetic-stats-output
```

正式案例必须根据实际 `case.json` 填写结果，不能复制示例。

## 示意结果

实际合成运行应得到：

- 输入 20 行，删除 1 条后续精确重复后分析数据 19 行；
- `response` 缺失 1 个，不插补；三个比较组各 6 个有效值；
- 数据问题记录 3 条：两个精确重复组成员和一个缺失；
- 4 项分析、3 条描述行、9 条推断/模型校平记录；
- 3 张真实 PNG：组间箱线图、OLS 残差—拟合图、Q-Q 图；
- `analysis_results.json`、`descriptive.csv`、`inferential.csv`、质量账本和 manifest 全部生成；
- 内部检查和独立结果校验均为 `all_checks_passed=true`。

状态为 `completed_with_review_items`，因为合成输入故意包含缺失、重复以及一个 Spearman 完全单调导致的区间不可定义项。这里的区间近似、关联方向和合成数值不构成任何领域结论。
